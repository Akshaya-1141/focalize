import re

from modules.classify import classify
from modules.ai_engine import _heuristic, is_concise_summary
from modules.database import sender_address


def test_otp_not_priority():
    cat, urg, reason = classify(
        sender="no-reply@accounts.google.com",
        subject="Your verification code",
        body="Your OTP is 123456",
        urgency=5,
    )
    assert cat == "otp"
    assert urg == 1
    assert reason == ""


def test_security_alert_not_priority():
    cat, urg, reason = classify(
        sender="no-reply@accounts.google.com",
        subject="Security alert",
        body="New sign-in on Windows",
        urgency=5,
    )
    assert cat == "security"
    assert reason == ""


def test_newsletter_not_priority():
    cat, urg, _reason = classify(
        sender="news@example.com",
        subject="Weekly newsletter",
        body="Unsubscribe here. Roundup of posts.",
        urgency=3,
    )
    assert cat in {"promo", "normal"}
    assert urg <= 2 or cat == "normal"


def test_deadline_is_priority():
    cat, urg, reason = classify(
        sender="ada@college.edu",
        subject="Viva schedule",
        body="Please reply. Deadline 20 Dec 2026. Meeting at 10am.",
        urgency=2,
    )
    assert cat in {"important", "critical"}
    assert urg >= 4
    assert "Deadline" in reason or "Meeting" in reason or "reply" in reason.lower()


def test_receipt_without_action_not_priority():
    cat, urg, reason = classify(
        sender="orders@shop.com",
        subject="Your order confirmation",
        body="Thanks for your order. Receipt attached. Payment received.",
        urgency=3,
    )
    assert cat == "receipt"
    assert reason == ""


def test_heuristic_lists_facts():
    body = (
        "Hello team, please review the attached bill for last month's hosting.\n"
        "Please pay invoice INV-9 of $40 by 2026-12-20.\n"
        "https://pay.example/inv\n"
        "Unsubscribe here to stop these notices.\n"
        "Best regards,\nBilling\n"
        "Reply to billing@example.com\n"
        "[Attachments]\ninvoice.pdf: line items and tax\n"
    )
    summary = _heuristic(
        body,
        "Billing <billing@example.com>",
        "Invoice due",
        "bullet",
        "2026-12-15T09:00:00+05:30",
    )["summary"]
    assert is_concise_summary(summary)
    assert "About:" in summary
    assert "Action:" in summary
    assert "Facts:" in summary
    assert re.search(r"(?im)^who:", summary) is None
    assert re.search(r"(?im)^why it matters:", summary) is None
    assert re.search(r"(?im)^ask:", summary) is None
    assert re.search(r"(?im)^money:", summary) is None
    assert re.search(r"(?im)^reply to:", summary) is None
    assert "$40" in summary
    assert "INV-9" in summary
    assert "Deadline" in summary
    assert "20 Dec 2026" in summary
    assert "T09:00" not in summary
    assert "Sent —" not in summary
    assert "when this mail was sent" not in summary.lower()
    assert "unsubscribe" not in summary.lower()
    assert "please review" in summary.lower() or "pay invoice" in summary.lower()
    assert "best regards" not in summary.lower()
    assert "invoice.pdf" in summary
    assert "line items" in summary.lower()
    assert "…" not in summary


def test_heuristic_skips_money_when_unrelated():
    body = (
        "The lab viva is scheduled for 20 Dec 2026 in room 12.\n"
        "Please bring your report and confirm you can attend.\n"
        "Reply to ada@college.edu\n"
        "View this email in a browser.\n"
    )
    summary = _heuristic(
        body,
        "Ada <ada@college.edu>",
        "Viva schedule",
        "bullet",
    )["summary"]
    assert is_concise_summary(summary)
    assert re.search(r"(?im)^money:", summary) is None
    assert "Event" in summary
    assert "20 Dec 2026" in summary
    assert "bring your report" in summary.lower()
    assert "view this email" not in summary.lower()
    assert re.search(r"(?im)^attachments:", summary) is None


def test_sender_address_normalizes():
    assert sender_address("Ada <ada@college.edu>") == "ada@college.edu"


def test_long_newsletter_mentioning_otp_not_classified_as_otp():
    long_body = ("Voice AI agents automate enterprise customer workflows. " * 90) + " They also handle KYC and OTP reminders."
    cat, _urg, _reason = classify(
        sender="digest@substack.com",
        subject="The Ultimate Voice AI Guide for Finance",
        body=long_body,
        urgency=2,
    )
    assert cat != "otp"


def test_ai_normalization_and_map_reduce_covers_full_mail():
    import json
    from unittest.mock import patch

    from modules import ai_engine

    # 1. Markdown/bullet formatting normalization preserves AI summary instead of reverting to heuristic
    raw_json = json.dumps(
        {
            "summary": "**About:** Team budget review.\n- GPU cluster costs $1200.\n**Action:**\n- Confirm sign-off by Friday.\n**Facts:**\n- Amount — $1200\n- Sent — 2026-12-16T10:00:00Z",
            "urgency_score": 4,
            "deadline": None,
            "action_items": ["Confirm sign-off by Friday"],
            "attachment_notes": {"budget.xlsx": "Lists GPU cluster ($1200) and audit ($850)."},
        }
    )
    with patch.object(ai_engine, "_discover_ollama_models", return_value=(["llama3.1:latest"], [])), patch.object(
        ai_engine, "_ollama_complete", return_value=(raw_json, "llama3.1:latest")
    ):
        res = ai_engine.extract_email(
            "Budget details attached.",
            sender="lead@company.com",
            subject="Budget review",
            use_slm=True,
        )
    assert res["engine_backend"] == "ollama:llama3.1:latest"
    assert "About:" in res["summary"] and "Action:" in res["summary"] and "Facts:" in res["summary"]
    assert "• GPU cluster costs $1200." in res["summary"]
    assert "Sent —" not in res["summary"]
    assert res["attachment_notes"]["budget.xlsx"].startswith("Lists GPU")

    # 2. Long mail >14K chars exercises map-reduce across ALL chunks including tail content
    seen_prompts: list[str] = []

    def fake_ollama(prompt: str, *, json_mode: bool = True, fast: bool = False):
        del fast
        seen_prompts.append(prompt)
        if not json_mode:
            return ("• Extracted key point from chunk.", "llama3.1:latest")
        return (raw_json, "llama3.1:latest")

    long_mail = ("Intro paragraph about system architecture.\n\n" * 650) + "TAIL_DEADLINE_MARKER: 2026-12-29."
    with patch.object(ai_engine, "_discover_ollama_models", return_value=(["llama3.1:latest"], [])), patch.object(
        ai_engine, "_ollama_complete", side_effect=fake_ollama
    ):
        res2 = ai_engine.extract_email(
            long_mail,
            sender="lead@company.com",
            subject="Long report",
            use_slm=True,
        )
    assert res2["engine_backend"] == "ollama:llama3.1:latest"
    assert any("TAIL_DEADLINE_MARKER" in p for p in seen_prompts)

    # 3. Structured JSON keys (about/actions/facts) cleanly separated without duplication
    structured_json = json.dumps(
        {
            "about": "Semester 5 project submission rules and cloud invoice notice.",
            "actions": ["Upload final report", "Pay cloud bill"],
            "facts": ["Deadline — 24 Dec 2026 — Final report", "Amount — USD 249.00 — Cloud bill"],
            "urgency_score": 5,
            "deadline": "2026-12-24",
            "attachment_notes": {"invoice.png": "USD 249.00 due 28 Dec 2026."},
        }
    )
    with patch.object(ai_engine, "_discover_ollama_models", return_value=(["llama3.1:latest"], [])), patch.object(
        ai_engine, "_ollama_complete", return_value=(structured_json, "llama3.1:latest")
    ):
        res3 = ai_engine.extract_email(
            "Please upload report by 24 Dec 2026 and pay USD 249.00.",
            sender="chair@college.edu",
            subject="Submission rules",
            use_slm=True,
        )
    assert res3["deadline"] == "2026-12-24"
    assert "Upload final report" in res3["summary"]
    assert "Deadline — 24 Dec 2026" in res3["summary"]
    assert res3["action_items"] == ["Upload final report", "Pay cloud bill"]


def test_gmail_verify_now_surfaces_app_password_error():
    from unittest.mock import patch

    from modules import sync_job

    with patch.object(sync_job, "verify_login", side_effect=Exception("[AUTHENTICATIONFAILED] Invalid credentials")):
        try:
            sync_job.start_sync(
                preset="Gmail",
                username="user@gmail.com",
                password="normalpassword",
                limit=50,
                store_secret=False,
                verify_now=True,
                force=True,
            )
            assert False, "Expected ValueError on failed Gmail login"
        except ValueError as exc:
            assert "16-character App Password" in str(exc)


def test_account_and_mailbox_isolation_and_disconnect_clears():
    import tempfile
    from pathlib import Path
    from unittest.mock import patch

    from modules import attachments as att
    from modules import database as db
    from modules import paths, pipeline, sync_job
    from modules.fetcher import ParsedMail

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        tmp_db = tmp_path / "test.db"
        tmp_att = tmp_path / "attachments"
        with (
            patch.object(paths, "DB_PATH", tmp_db),
            patch.object(db, "DB_PATH", tmp_db),
            patch.object(paths, "ATTACH_DIR", tmp_att),
            patch.object(att, "ATTACH_DIR", tmp_att),
            patch.object(sync_job, "delete_secret"),
        ):
            db.init_db()
            shared_id = "<shared-msg-1@example.com>"
            mail_a = ParsedMail(
                message_id=shared_id,
                sender="alice@college.edu",
                subject="Account A Tuition Receipt",
                date_received="2026-12-16T08:00:00+00:00",
                body="Account A content due 2026-12-20.",
            )
            mail_b = ParsedMail(
                message_id=shared_id,
                sender="bob@college.edu",
                subject="Account B Lab Exam",
                date_received="2026-12-16T09:00:00+00:00",
                body="Account B exam on 2026-12-22.",
            )
            pipeline.process_message(
                mail_a, use_slm=False, owner_user="user_a", mailbox_user="a@gmail.com"
            )
            pipeline.process_message(
                mail_b, use_slm=False, owner_user="user_b", mailbox_user="b@gmail.com"
            )
            db.set_user_setting("user_a", "imap_user", "a@gmail.com")
            db.set_user_setting("user_a", "mailbox_connected", "1")
            db.set_user_setting("user_b", "imap_user", "b@gmail.com")
            db.set_user_setting("user_b", "mailbox_connected", "1")

            rows_a = db.query_messages(
                "inbox", "newest", "", owner_user="user_a", mailbox_user="a@gmail.com"
            )
            rows_b = db.query_messages(
                "inbox", "newest", "", owner_user="user_b", mailbox_user="b@gmail.com"
            )
            assert [r["subject"] for r in rows_a] == ["Account A Tuition Receipt"]
            assert [r["subject"] for r in rows_b] == ["Account B Lab Exam"]

            # Disconnected mailbox must show no messages or dashboard stats
            assert (
                db.query_messages(
                    "inbox", "newest", "", owner_user="user_a", mailbox_user=""
                )
                == []
            )
            stats_disc = db.dashboard_stats(
                "weekly", owner_user="user_a", mailbox_user=""
            )
            assert stats_disc["total"] == 0

            # Disconnecting user_a wipes user_a rows & settings without touching user_b
            sync_job.disconnect(owner_user="user_a")
            assert db.get_user_setting("user_a", "imap_user") == ""
            assert db.get_user_setting("user_a", "mailbox_connected") == "0"
            assert db.list_emails(owner_user="user_a", mailbox_user="a@gmail.com") == []
            assert (
                len(db.list_emails(owner_user="user_b", mailbox_user="b@gmail.com")) == 1
            )


def test_dns_error_retry_and_friendly_message():
    import socket
    from unittest.mock import MagicMock, patch

    from modules import fetcher, sync_job

    dns_exc = socket.gaierror(11001, "getaddrinfo failed")
    msg = sync_job._imap_friendly_error("Gmail", dns_exc)
    assert "getaddrinfo" not in msg.lower()
    assert "11001" not in msg
    assert "Offline or DNS unreachable for Gmail" in msg

    fake_box = MagicMock()
    calls = {"n": 0}

    def flaky_imap(_host, _port, timeout=15):
        calls["n"] += 1
        if calls["n"] == 1:
            raise socket.gaierror(11001, "getaddrinfo failed")
        return fake_box

    with patch.object(fetcher.imaplib, "IMAP4_SSL", side_effect=flaky_imap), patch.object(
        fetcher.time, "sleep"
    ):
        box = fetcher.open_mailbox("imap.gmail.com", 993, "u@gmail.com", "apppw", retries=2)
    assert box is fake_box
    assert calls["n"] == 2


def test_summary_sections_never_repeat_and_drop_junk():
    import json
    from unittest.mock import patch

    from modules import ai_engine

    noisy_ai_json = json.dumps(
        {
            "about": "Tomorrow's team meeting has been rescheduled to today at 3 PM in Room 204. Attend the meeting.",
            "actions": ["Attend the meeting in Room 204 at 3 PM today", "Consider reading more on our website", "[]"],
            "facts": [
                "Meeting scheduled for today at 3 PM in Room 204",
                "Deadline: null",
                "Event: None provided.",
                "[REDACTED_API_KEY]",
                "Room — Room 204",
            ],
            "urgency_score": 4,
            "deadline": None,
        }
    )
    with patch.object(ai_engine, "_discover_ollama_models", return_value=(["llama3.1:latest"], [])), patch.object(
        ai_engine, "_ollama_complete", return_value=(noisy_ai_json, "llama3.1:latest")
    ):
        res = ai_engine.extract_email(
            "Tomorrow's team meeting has been rescheduled to today at 3 PM in Room 204.",
            sender="lead@college.edu",
            subject="Meeting notes",
            use_slm=True,
        )
    summary = res["summary"]
    assert "Attend the meeting." not in summary.split("Action:", 1)[0]
    assert "[]" not in summary
    assert "null" not in summary.lower()
    assert "none provided" not in summary.lower()
    assert "[REDACTED_API_KEY]" not in summary
    assert "Meeting scheduled for today" not in summary
    assert "Action: None" not in summary

    # Heuristic mode never repeats Amount twice across About and Facts
    h = ai_engine.extract_email(
        "Monthly service billing notification.\nPlease arrange payment before cutoff.\n[Attachments]\ninvoice.pdf: INV-2041 total Rs 8,400 due 2026-12-25",
        sender="billing@vendor.com",
        subject="Billing notice",
        use_slm=False,
    )
    about_h = ai_engine._briefing_field(h["summary"], "About")
    action_h = ai_engine._briefing_field(h["summary"], "Action")
    assert "Amount Rs 8,400" not in about_h
    assert "8,400" not in about_h and "8,400" not in action_h
    assert "Amount — Rs 8,400" in h["summary"]


if __name__ == "__main__":
    test_otp_not_priority()
    test_security_alert_not_priority()
    test_newsletter_not_priority()
    test_deadline_is_priority()
    test_receipt_without_action_not_priority()
    test_heuristic_lists_facts()
    test_heuristic_skips_money_when_unrelated()
    test_sender_address_normalizes()
    test_long_newsletter_mentioning_otp_not_classified_as_otp()
    test_ai_normalization_and_map_reduce_covers_full_mail()
    test_gmail_verify_now_surfaces_app_password_error()
    test_account_and_mailbox_isolation_and_disconnect_clears()
    test_dns_error_retry_and_friendly_message()
    test_summary_sections_never_repeat_and_drop_junk()
    print("ok")
