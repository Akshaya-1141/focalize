from __future__ import annotations

import json
from typing import Any

from modules import database as db
from modules.ai_engine import CONCISE_STYLE, extract_email, summarize_attachment
from modules.attachments import mail_body_text
from modules.classify import classify
from modules.contacts import extract_contact
from modules.fetcher import ParsedMail
from modules.security import redact


def enrich_attachment_summaries(
    records: list[dict[str, Any]],
    att_notes: dict[str, str],
    *,
    use_slm: bool = True,
) -> list[dict[str, Any]]:
    """Populate each attachment's summary using AI notes or per-file AI summarization."""
    if not records:
        return records
    lowered_notes = {k.lower().strip(): v for k, v in (att_notes or {}).items() if k and v}
    updated: list[dict[str, Any]] = []
    for rec in records:
        item = dict(rec)
        if item.get("needs_password"):
            updated.append(item)
            continue
        name = str(item.get("filename") or "").strip()
        text = str(item.get("text") or "").strip()
        note = (att_notes or {}).get(name) or lowered_notes.get(name.lower()) or ""
        if not note and use_slm and text and not item.get("ai_summarized"):
            if len(text) > 20:
                note = summarize_attachment(name or "attachment", text, ctype=str(item.get("type") or ""))
        if note:
            item["summary"] = note
            item["ai_summarized"] = True
        updated.append(item)
    return updated


def process_message(
    mail: ParsedMail,
    summary_style: str = CONCISE_STYLE,
    source: str = "imap",
    *,
    use_slm: bool = False,
    owner_user: str = "",
    mailbox_user: str = "",
) -> dict:
    existing = db.get_email(
        mail.message_id, owner_user=owner_user, mailbox_user=mailbox_user
    )
    if existing and not db.needs_slm_upgrade(
        mail.message_id, owner_user=owner_user, mailbox_user=mailbox_user
    ):
        return existing

    combined = mail_body_text(mail.body or "")
    attach = (mail.attachment_text or "").strip()
    if attach:
        combined = f"{combined}\n\n[Attachments]\n{attach}".strip()
    sanitized, count, kinds = redact(combined)
    pinned = db.match_pin(mail.sender, mail.subject)
    contact = extract_contact(
        sender=mail.sender,
        reply_to=mail.reply_to,
        body=f"{mail.body}\n{mail.attachment_text}",
    )
    extraction = extract_email(
        sanitized,
        sender=mail.sender,
        subject=mail.subject,
        style=summary_style,
        use_slm=use_slm,
        sent_date=mail.date_received or "",
    )
    atts = enrich_attachment_summaries(
        mail.attachments or [],
        extraction.get("attachment_notes") or {},
        use_slm=use_slm and extraction.get("engine_backend") != "heuristic",
    )
    urgency = int(extraction.get("urgency_score") or 1)
    category, urgency, reason = classify(
        sender=mail.sender,
        subject=mail.subject,
        body=sanitized,
        urgency=urgency,
        pinned=bool(pinned),
    )

    prior_ack = existing.get("acknowledged", 0) if existing else 0
    prior_checks = existing.get("action_checks") if existing else json.dumps([])
    prior_fav = existing.get("is_favorite", 0) if existing else 0
    if not prior_fav and db.sender_is_favorite(
        mail.sender, owner_user=owner_user, mailbox_user=mailbox_user
    ):
        prior_fav = 1

    record = {
        "owner_user": owner_user,
        "mailbox_user": mailbox_user,
        "message_id": mail.message_id,
        "sender": mail.sender,
        "subject": mail.subject,
        "date_received": mail.date_received,
        "raw_body": mail.body,
        "sanitized_body": sanitized,
        "redaction_count": count,
        "summary": extraction.get("summary") or "",
        "summary_style": extraction.get("summary_style") or CONCISE_STYLE,
        "urgency_score": urgency,
        "deadline": extraction.get("deadline"),
        "action_items": json.dumps(extraction.get("action_items") or []),
        "is_user_pinned": 1 if pinned else 0,
        "processed_at": db.utc_now(),
        "acknowledged": prior_ack,
        "action_checks": prior_checks,
        "redaction_audit": json.dumps(kinds),
        "engine_backend": extraction.get("engine_backend") or "heuristic",
        "is_favorite": prior_fav,
        "source": source,
        "contact_email": contact.get("email") or "",
        "contact_phone": contact.get("phone") or "",
        "category": category,
        "priority_reason": reason,
        "attachments": json.dumps(atts),
    }
    db.upsert_email(record)
    _notify_if_needed(record)
    return record


def process_batch(
    mails: list[ParsedMail],
    summary_style: str = CONCISE_STYLE,
    source: str = "imap",
    *,
    use_slm: bool = False,
    on_each=None,
    owner_user: str = "",
    mailbox_user: str = "",
) -> tuple[int, int]:
    processed = 0
    skipped = 0
    for mail in mails:
        if db.is_processed(
            mail.message_id, owner_user=owner_user, mailbox_user=mailbox_user
        ) and not (
            use_slm
            and db.needs_slm_upgrade(
                mail.message_id, owner_user=owner_user, mailbox_user=mailbox_user
            )
        ):
            skipped += 1
            continue
        process_message(
            mail,
            summary_style,
            source=source,
            use_slm=use_slm,
            owner_user=owner_user,
            mailbox_user=mailbox_user,
        )
        processed += 1
        if on_each:
            on_each(processed, skipped)
    return processed, skipped


def _notify_if_needed(record: dict) -> None:
    from modules.classify import is_priority_category

    if not is_priority_category(record.get("category") or ""):
        return
    try:
        from plyer import notification

        notification.notify(
            title="Focalize — needs you",
            message=(record.get("subject") or "Priority mail")[:120],
            timeout=4,
        )
    except Exception:
        pass
