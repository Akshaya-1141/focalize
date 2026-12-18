from __future__ import annotations

import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from email.utils import parseaddr
from typing import Any, Iterator
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from modules.paths import DB_PATH, ensure_storage


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    ensure_storage()
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def _read_setting_conn(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute(
        "SELECT value FROM app_settings WHERE key = ?", (key,)
    ).fetchone()
    return row["value"] if row else None


def attachment_scope(owner_user: str = "", mailbox_user: str = "") -> str:
    if owner_user or mailbox_user:
        return f"{owner_user}|{mailbox_user}"
    return ""


def init_db() -> None:
    with connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS local_users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS local_sessions (
                token TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(user_id) REFERENCES local_users(id)
            )
            """
        )
        cols = {
            row[1]
            for row in conn.execute("PRAGMA table_info(processed_emails)").fetchall()
        }
        if cols and "owner_user" not in cols:
            conn.execute("DROP TABLE processed_emails")
            legacy_imap = (_read_setting_conn(conn, "imap_user") or "").strip()
            if legacy_imap.lower() == "aishwaryagowda0706@gmail.com":
                has_aish = conn.execute(
                    "SELECT 1 FROM local_users WHERE username = ?", ("aishwarya",)
                ).fetchone()
                already = _read_setting_conn(conn, "u:aishwarya:imap_user")
                if has_aish and not already:
                    for k in (
                        "imap_user",
                        "imap_host",
                        "imap_port",
                        "imap_preset",
                        "mailbox_connected",
                        "imap_backfill",
                    ):
                        v = _read_setting_conn(conn, k)
                        if v is not None:
                            conn.execute(
                                "INSERT INTO app_settings (key, value) VALUES (?, ?) "
                                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                                (f"u:aishwarya:{k}", v),
                            )
            conn.execute(
                "DELETE FROM app_settings WHERE key IN "
                "('imap_user', 'imap_host', 'imap_port', 'imap_preset', 'mailbox_connected', 'imap_backfill')"
            )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS processed_emails (
                owner_user TEXT NOT NULL DEFAULT '',
                mailbox_user TEXT NOT NULL DEFAULT '',
                message_id TEXT NOT NULL,
                sender TEXT,
                subject TEXT,
                date_received TEXT,
                raw_body TEXT,
                sanitized_body TEXT,
                redaction_count INTEGER,
                summary TEXT,
                summary_style TEXT,
                urgency_score INTEGER,
                deadline TEXT,
                action_items TEXT,
                is_user_pinned INTEGER DEFAULT 0,
                processed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                acknowledged INTEGER DEFAULT 0,
                action_checks TEXT,
                redaction_audit TEXT,
                engine_backend TEXT,
                is_favorite INTEGER DEFAULT 0,
                source TEXT,
                contact_email TEXT,
                contact_phone TEXT,
                category TEXT,
                priority_reason TEXT,
                attachments TEXT,
                PRIMARY KEY (owner_user, mailbox_user, message_id)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS priority_rules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                rule_type TEXT,
                value TEXT UNIQUE
            )
            """
        )
        _ensure_columns(
            conn,
            "processed_emails",
            {
                "owner_user": "TEXT NOT NULL DEFAULT ''",
                "mailbox_user": "TEXT NOT NULL DEFAULT ''",
                "acknowledged": "INTEGER DEFAULT 0",
                "action_checks": "TEXT",
                "redaction_audit": "TEXT",
                "engine_backend": "TEXT",
                "is_favorite": "INTEGER DEFAULT 0",
                "source": "TEXT",
                "contact_email": "TEXT",
                "contact_phone": "TEXT",
                "category": "TEXT",
                "priority_reason": "TEXT",
                "attachments": "TEXT",
            },
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_mail_owner ON processed_emails(owner_user, mailbox_user)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_mail_date ON processed_emails(date_received)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_mail_ack ON processed_emails(acknowledged)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_mail_fav ON processed_emails(is_favorite)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_mail_cat ON processed_emails(category)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_mail_source ON processed_emails(source)"
        )
        existing = conn.execute(
            "SELECT value FROM app_settings WHERE key = 'installed_at'"
        ).fetchone()
        if not existing:
            conn.execute(
                "INSERT INTO app_settings (key, value) VALUES ('installed_at', ?)",
                (utc_now(),),
            )
        if conn.execute("SELECT COUNT(*) AS n FROM priority_rules").fetchone()["n"] == 0:
            conn.execute(
                "INSERT OR IGNORE INTO priority_rules (rule_type, value) VALUES (?, ?)",
                ("pin", "@college.edu"),
            )


def _ensure_columns(conn: sqlite3.Connection, table: str, cols: dict[str, str]) -> None:
    present = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    for name, decl in cols.items():
        if name not in present:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")


def get_setting(key: str, default: str | None = None) -> str | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT value FROM app_settings WHERE key = ?", (key,)
        ).fetchone()
        return row["value"] if row else default


def set_setting(key: str, value: str) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO app_settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )


def get_user_setting(
    owner_user: str, key: str, default: str | None = None
) -> str | None:
    scoped = f"u:{owner_user}:{key}" if owner_user else key
    return get_setting(scoped, default)


def set_user_setting(owner_user: str, key: str, value: str) -> None:
    scoped = f"u:{owner_user}:{key}" if owner_user else key
    set_setting(scoped, value)


def has_local_users() -> bool:
    with connect() as conn:
        n = conn.execute("SELECT COUNT(*) AS n FROM local_users").fetchone()["n"]
        return int(n) > 0


def create_local_user(username: str, password_hash: str) -> dict[str, Any]:
    with connect() as conn:
        try:
            cur = conn.execute(
                "INSERT INTO local_users (username, password_hash, created_at) VALUES (?, ?, ?)",
                (username, password_hash, utc_now()),
            )
        except sqlite3.IntegrityError as exc:
            raise ValueError("That username is already used on this device.") from exc
        row = conn.execute(
            "SELECT id, username FROM local_users WHERE id = ?", (cur.lastrowid,)
        ).fetchone()
        return dict(row)


def get_local_user_by_name(username: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT id, username, password_hash FROM local_users WHERE username = ?",
            (username,),
        ).fetchone()
        return dict(row) if row else None


def create_session(user_id: int, token: str) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO local_sessions (token, user_id, created_at) VALUES (?, ?, ?)",
            (token, user_id, utc_now()),
        )


def delete_session(token: str) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM local_sessions WHERE token = ?", (token,))


def get_user_by_session(token: str) -> dict[str, Any] | None:
    if not token:
        return None
    with connect() as conn:
        row = conn.execute(
            """
            SELECT u.id, u.username
            FROM local_sessions s
            JOIN local_users u ON u.id = s.user_id
            WHERE s.token = ?
            """,
            (token,),
        ).fetchone()
        return dict(row) if row else None


def installed_at() -> str:
    return get_setting("installed_at") or utc_now()


def clear_mailbox_emails(owner_user: str = "", mailbox_user: str = "") -> int:
    from modules.attachments import clear_attachment_store

    with connect() as conn:
        if mailbox_user:
            rows = conn.execute(
                "SELECT message_id, mailbox_user FROM processed_emails WHERE owner_user = ? AND mailbox_user = ?",
                (owner_user, mailbox_user),
            ).fetchall()
            cur = conn.execute(
                "DELETE FROM processed_emails WHERE owner_user = ? AND mailbox_user = ?",
                (owner_user, mailbox_user),
            )
        else:
            rows = conn.execute(
                "SELECT message_id, mailbox_user FROM processed_emails WHERE owner_user = ?",
                (owner_user,),
            ).fetchall()
            cur = conn.execute(
                "DELETE FROM processed_emails WHERE owner_user = ?",
                (owner_user,),
            )
        n = int(cur.rowcount or 0)
    for row in rows:
        clear_attachment_store(
            str(row["message_id"] or ""),
            scope=attachment_scope(owner_user, str(row["mailbox_user"] or "")),
        )
    return n


def is_processed(
    message_id: str, owner_user: str = "", mailbox_user: str = ""
) -> bool:
    if owner_user and not mailbox_user:
        return False
    with connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM processed_emails WHERE owner_user = ? AND mailbox_user = ? AND message_id = ?",
            (owner_user, mailbox_user, message_id),
        ).fetchone()
        return row is not None


def get_email(
    message_id: str, owner_user: str = "", mailbox_user: str = ""
) -> dict[str, Any] | None:
    if owner_user and not mailbox_user:
        return None
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM processed_emails WHERE owner_user = ? AND mailbox_user = ? AND message_id = ?",
            (owner_user, mailbox_user, message_id),
        ).fetchone()
        return dict(row) if row else None


def needs_slm_upgrade(
    message_id: str, owner_user: str = "", mailbox_user: str = ""
) -> bool:
    from modules.ai_engine import CONCISE_STYLE

    row = get_email(message_id, owner_user=owner_user, mailbox_user=mailbox_user)
    if not row:
        return True
    backend = (row.get("engine_backend") or "").lower()
    style = row.get("summary_style") or ""
    has_pending_vision = any(rec.get("vision_pending") for rec in _decode_attachments(row))
    return backend in {"", "heuristic", "pending"} or style != CONCISE_STYLE or has_pending_vision


def upsert_email(record: dict[str, Any]) -> None:
    fields = [
        "owner_user",
        "mailbox_user",
        "message_id",
        "sender",
        "subject",
        "date_received",
        "raw_body",
        "sanitized_body",
        "redaction_count",
        "summary",
        "summary_style",
        "urgency_score",
        "deadline",
        "action_items",
        "is_user_pinned",
        "processed_at",
        "acknowledged",
        "action_checks",
        "redaction_audit",
        "engine_backend",
        "is_favorite",
        "source",
        "contact_email",
        "contact_phone",
        "category",
        "priority_reason",
        "attachments",
    ]
    placeholders = ", ".join("?" for _ in fields)
    assignments = ", ".join(
        f"{f} = excluded.{f}"
        for f in fields
        if f not in {"owner_user", "mailbox_user", "message_id", "acknowledged", "action_checks", "is_favorite"}
    )
    values = [
        (record.get(f) or "") if f in {"owner_user", "mailbox_user"} else record.get(f)
        for f in fields
    ]
    with connect() as conn:
        conn.execute(
            f"""
            INSERT INTO processed_emails ({", ".join(fields)})
            VALUES ({placeholders})
            ON CONFLICT(owner_user, mailbox_user, message_id) DO UPDATE SET {assignments}
            """,
            values,
        )


def list_emails(
    owner_user: str = "", mailbox_user: str = ""
) -> list[dict[str, Any]]:
    if owner_user and not mailbox_user:
        return []
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM processed_emails WHERE owner_user = ? AND mailbox_user = ? "
            "ORDER BY datetime(date_received) DESC, processed_at DESC",
            (owner_user, mailbox_user),
        ).fetchall()
        return [dict(r) for r in rows]


def list_message_ids(
    owner_user: str = "", mailbox_user: str = ""
) -> set[str]:
    if owner_user and not mailbox_user:
        return set()
    with connect() as conn:
        rows = conn.execute(
            "SELECT message_id FROM processed_emails WHERE owner_user = ? AND mailbox_user = ?",
            (owner_user, mailbox_user),
        ).fetchall()
        return {str(r["message_id"]) for r in rows if r["message_id"]}


def list_rules() -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM priority_rules ORDER BY id DESC"
        ).fetchall()
        return [dict(r) for r in rows]


def match_pin(sender: str, subject: str) -> bool:
    sender = sender or ""
    subject = subject or ""
    hay = f"{sender} {subject}".lower()
    addrs = re.findall(r"[\w.+\-]+@([\w.\-]+)", sender.lower())
    for rule in list_rules():
        value = (rule.get("value") or "").strip().lower()
        if not value:
            continue
        if value in hay:
            return True
        if value.startswith("@"):
            domain = value[1:]
            for host in addrs:
                if host == domain or host.endswith("." + domain):
                    return True
    return False


def effective_urgency(row: dict[str, Any]) -> int:
    score = int(row.get("urgency_score") or 1)
    if int(row.get("is_user_pinned") or 0):
        return 5
    return max(1, min(5, score))


def set_acknowledged(
    message_id: str,
    value: bool = True,
    owner_user: str = "",
    mailbox_user: str = "",
) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE processed_emails SET acknowledged = ? WHERE owner_user = ? AND mailbox_user = ? AND message_id = ?",
            (1 if value else 0, owner_user, mailbox_user, message_id),
        )


DATE_TOKEN = re.compile(r"20\d{2}-\d{2}-\d{2}")


def _date_only(value: str | None, tz_name: str = "") -> str:
    if not value:
        return ""
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        if tz_name:
            try:
                dt = dt.astimezone(ZoneInfo(tz_name))
            except ZoneInfoNotFoundError:
                pass
        return dt.date().isoformat()
    except ValueError:
        m = DATE_TOKEN.search(value)
        return m.group(0) if m else value[:10]


def parse_search(query: str) -> tuple[str | None, str | None, list[str]]:
    rest = (query or "").strip()
    date_from = date_to = None
    ranged = re.search(
        r"(20\d{2}-\d{2}-\d{2})\s*\.\.\s*(20\d{2}-\d{2}-\d{2})", rest
    )
    if ranged:
        date_from, date_to = ranged.group(1), ranged.group(2)
        rest = rest[: ranged.start()] + " " + rest[ranged.end() :]
    for label, dest in (("after", "from"), ("from", "from"), ("before", "to"), ("to", "to")):
        matched = re.search(rf"\b{label}:(20\d{{2}}-\d{{2}}-\d{{2}})", rest, re.I)
        if matched:
            if dest == "from":
                date_from = matched.group(1)
            else:
                date_to = matched.group(1)
            rest = rest[: matched.start()] + " " + rest[matched.end() :]
    leftover = re.search(r"\bdate:(20\d{2}-\d{2}-\d{2})", rest, re.I)
    if leftover:
        date_from = date_to = leftover.group(1)
        rest = rest[: leftover.start()] + " " + rest[leftover.end() :]
    terms = [t for t in re.split(r"\s+", rest.strip()) if t]
    return date_from, date_to, terms


def _whole_word(haystack: str, term: str) -> bool:
    if not term:
        return True
    pattern = r"(?<![A-Za-z0-9_])" + re.escape(term) + r"(?![A-Za-z0-9_])"
    return re.search(pattern, haystack, re.IGNORECASE) is not None


def demo_visible() -> bool:
    return (get_setting("demo_visible") or "") == "1"


def set_demo_visible(value: bool) -> None:
    set_setting("demo_visible", "1" if value else "0")


def reclassify_stored(owner_user: str = "", mailbox_user: str = "") -> None:
    from modules.classify import classify

    rows = list_emails(owner_user=owner_user, mailbox_user=mailbox_user)
    with connect() as conn:
        for row in rows:
            cat, urg, reason = classify(
                sender=row.get("sender") or "",
                subject=row.get("subject") or "",
                body=row.get("sanitized_body") or row.get("raw_body") or "",
                urgency=int(row.get("urgency_score") or 1),
                pinned=bool(int(row.get("is_user_pinned") or 0)),
            )
            conn.execute(
                "UPDATE processed_emails SET category = ?, urgency_score = ?, priority_reason = ? "
                "WHERE owner_user = ? AND mailbox_user = ? AND message_id = ?",
                (cat, urg, reason, owner_user, mailbox_user, row["message_id"]),
            )


def _local_today(tz_name: str = "") -> date:
    now = datetime.now(timezone.utc)
    if tz_name:
        try:
            now = now.astimezone(ZoneInfo(tz_name))
        except ZoneInfoNotFoundError:
            pass
    return now.date()


def _period_span(period: str) -> int:
    if period == "daily":
        return 1
    if period == "weekly":
        return 7
    return 30


def _period_bounds(period: str, tz_name: str = "") -> tuple[date, date]:
    end = _local_today(tz_name)
    start = end - timedelta(days=_period_span(period) - 1)
    return start, end


def _fmt_day(value: date) -> str:
    return f"{value.day} {value.strftime('%b')}"


def _sender_label(row: dict[str, Any]) -> str:
    raw = (row.get("sender") or "Unknown").strip()
    return raw.split("<")[0].strip().strip('"') or "Unknown"


def _is_priority_row(row: dict[str, Any]) -> bool:
    from modules.classify import is_priority_category

    return is_priority_category(row.get("category") or "")


def _is_promo_row(row: dict[str, Any]) -> bool:
    return (row.get("category") or "").lower() == "promo"


def _deadline_iso(row: dict[str, Any]) -> str:
    raw = (row.get("deadline") or "").strip()
    if raw in {"", "None", "null"}:
        return ""
    match = DATE_TOKEN.search(raw)
    return match.group(0) if match else ""


def _bucket_rows(
    rows: list[dict[str, Any]], tz_name: str
) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        day = _date_only(row.get("date_received"), tz_name)
        if not day:
            continue
        out.setdefault(day, []).append(row)
    return out


def _metrics_for(rows: list[dict[str, Any]]) -> dict[str, int]:
    total = len(rows)
    promo = sum(1 for r in rows if _is_promo_row(r))
    needs = sum(
        1 for r in rows if _is_priority_row(r) and int(r.get("acknowledged") or 0) == 0
    )
    cleared = sum(1 for r in rows if int(r.get("acknowledged") or 0) == 1)
    share = int(round((promo / total) * 100)) if total else 0
    return {
        "total": total,
        "promo": promo,
        "needs_you": needs,
        "cleared": cleared,
        "promo_share": share,
        "priority": sum(1 for r in rows if _is_priority_row(r)),
    }


def _spark_series(
    buckets: dict[str, list[dict[str, Any]]],
    end: date,
    key: str,
    days: int = 7,
) -> list[int]:
    series: list[int] = []
    for offset in range(days - 1, -1, -1):
        day = (end - timedelta(days=offset)).isoformat()
        metrics = _metrics_for(buckets.get(day, []))
        series.append(int(metrics.get(key) or 0))
    return series


def dashboard_stats(
    period: str,
    tz_name: str = "",
    owner_user: str = "",
    mailbox_user: str = "",
) -> dict[str, Any]:
    start, end = _period_bounds(period, tz_name)
    span = (end - start).days + 1
    prev_end = start - timedelta(days=1)
    prev_start = prev_end - timedelta(days=span - 1)
    rows = [
        r
        for r in list_emails(owner_user=owner_user, mailbox_user=mailbox_user)
        if not is_sample_row(r)
    ]
    buckets = _bucket_rows(rows, tz_name)

    def in_window(begin: date, finish: date) -> list[dict[str, Any]]:
        collected: list[dict[str, Any]] = []
        cursor = begin
        while cursor <= finish:
            collected.extend(buckets.get(cursor.isoformat(), []))
            cursor += timedelta(days=1)
        return collected

    current_rows = in_window(start, end)
    previous_rows = in_window(prev_start, prev_end)
    now_m = _metrics_for(current_rows)
    prev_m = _metrics_for(previous_rows)

    by_day = []
    peak = 1
    cursor = start
    while cursor <= end:
        day_rows = buckets.get(cursor.isoformat(), [])
        m = _metrics_for(day_rows)
        other = max(0, m["total"] - m["priority"] - m["promo"])
        peak = max(peak, m["total"])
        by_day.append(
            {
                "day": cursor.isoformat(),
                "label": _fmt_day(cursor),
                "priority": m["priority"],
                "promo": m["promo"],
                "other": other,
                "total": m["total"],
            }
        )
        cursor += timedelta(days=1)

    senders: dict[str, int] = {}
    for row in current_rows:
        key = _sender_label(row)
        senders[key] = senders.get(key, 0) + 1
    ranked = sorted(senders.items(), key=lambda kv: kv[1], reverse=True)[:6]
    top_senders = [
        {
            "sender": name,
            "count": count,
            "share": round(count / now_m["total"], 3) if now_m["total"] else 0,
        }
        for name, count in ranked
    ]

    attention_src = [
        r
        for r in current_rows
        if _is_priority_row(r) and int(r.get("acknowledged") or 0) == 0
    ]
    attention_src.sort(
        key=lambda r: (effective_urgency(r), r.get("date_received") or ""),
        reverse=True,
    )
    attention = [
        {
            "id": row["message_id"],
            "sender": _sender_label(row),
            "subject": row.get("subject") or "",
            "urgency": effective_urgency(row),
            "deadline": _deadline_iso(row) or None,
        }
        for row in attention_src[:6]
    ]

    today_s = end.isoformat()
    deadline_rows: list[tuple[str, dict[str, Any]]] = []
    for row in rows:
        due = _deadline_iso(row)
        if not due or due < today_s:
            continue
        if int(row.get("acknowledged") or 0) == 1:
            continue
        deadline_rows.append((due, row))
    deadline_rows.sort(key=lambda item: item[0])
    deadlines = [
        {
            "id": row["message_id"],
            "sender": _sender_label(row),
            "subject": row.get("subject") or "",
            "deadline": due,
        }
        for due, row in deadline_rows[:6]
    ]

    range_label = (
        _fmt_day(start) if start == end else f"{_fmt_day(start)} – {_fmt_day(end)}"
    )
    parts: list[str] = []
    if now_m["needs_you"]:
        parts.append(f"{now_m['needs_you']} in Priority")
    if now_m["total"]:
        parts.append(f"{now_m['promo_share']}% promotional")
    if now_m["cleared"]:
        parts.append(f"{now_m['cleared']} cleared")
    headline = " · ".join(parts)

    def kpi(key: str, label: str, unit: str = "") -> dict[str, Any]:
        return {
            "id": key,
            "label": label,
            "value": now_m[key],
            "previous": prev_m[key],
            "delta": now_m[key] - prev_m[key],
            "unit": unit,
            "spark": _spark_series(buckets, end, key),
        }

    return {
        "period": period,
        "tz": tz_name,
        "range": {"from": start.isoformat(), "to": end.isoformat()},
        "range_label": range_label,
        "headline": headline,
        "total": now_m["total"],
        "priority": now_m["priority"],
        "promo": now_m["promo"],
        "completed": now_m["cleared"],
        "kpis": [
            kpi("needs_you", "Priority"),
            kpi("cleared", "Cleared"),
            kpi("promo_share", "Promo share", "%"),
        ],
        "by_day": by_day,
        "peak": peak,
        "attention": attention,
        "deadlines": deadlines,
        "top_senders": top_senders,
        "summary": headline,
    }


def is_sample_row(row: dict[str, Any]) -> bool:
    mid = (row.get("message_id") or "").lower()
    sender = (row.get("sender") or "").lower()
    source = (row.get("source") or "demo").lower()
    if source == "demo":
        return True
    if "focalize.local" in mid or "att-test@" in mid:
        return True
    if "ada@college.edu" in sender:
        return True
    return False


def purge_demo_emails() -> int:
    with connect() as conn:
        cur = conn.execute(
            """
            DELETE FROM processed_emails
            WHERE ifnull(source, 'demo') = 'demo'
               OR lower(message_id) LIKE '%focalize.local%'
               OR lower(message_id) LIKE '%att-test@%'
               OR lower(ifnull(sender, '')) LIKE '%ada@college.edu%'
            """
        )
        n = cur.rowcount if cur.rowcount is not None else 0
    set_demo_visible(False)
    return int(n)


def sender_address(sender: str) -> str:
    _name, addr = parseaddr(sender or "")
    addr = (addr or "").strip().lower()
    if "@" in addr:
        return addr
    return (sender or "").strip().lower()


def sender_is_favorite(
    sender: str, owner_user: str = "", mailbox_user: str = ""
) -> bool:
    if owner_user and not mailbox_user:
        return False
    key = sender_address(sender)
    if not key:
        return False
    with connect() as conn:
        rows = conn.execute(
            "SELECT sender FROM processed_emails WHERE owner_user = ? AND mailbox_user = ? AND is_favorite = 1",
            (owner_user, mailbox_user),
        ).fetchall()
    return any(sender_address(r["sender"] or "") == key for r in rows)


def set_favorite(
    message_id: str,
    value: bool | None = None,
    owner_user: str = "",
    mailbox_user: str = "",
) -> int:
    row = get_email(message_id, owner_user=owner_user, mailbox_user=mailbox_user)
    if not row:
        return 0
    if value is None:
        nxt = 0 if int(row.get("is_favorite") or 0) else 1
    else:
        nxt = 1 if value else 0
    key = sender_address(row.get("sender") or "")
    with connect() as conn:
        rows = conn.execute(
            "SELECT message_id, sender FROM processed_emails WHERE owner_user = ? AND mailbox_user = ?",
            (owner_user, mailbox_user),
        ).fetchall()
        ids = [
            r["message_id"]
            for r in rows
            if sender_address(r["sender"] or "") == key
        ]
        if not ids:
            ids = [message_id]
        conn.executemany(
            "UPDATE processed_emails SET is_favorite = ? WHERE owner_user = ? AND mailbox_user = ? AND message_id = ?",
            [(nxt, owner_user, mailbox_user, mid) for mid in ids],
        )
    return nxt


def to_heading(row: dict[str, Any]) -> dict[str, Any]:
    deadline = row.get("deadline")
    if deadline in ("None", "null", ""):
        deadline = None
    return {
        "id": row["message_id"],
        "sender": row.get("sender") or "",
        "subject": row.get("subject") or "",
        "date": row.get("date_received") or "",
        "urgency": effective_urgency(row),
        "deadline": deadline,
        "completed": bool(int(row.get("acknowledged") or 0)),
        "favorite": bool(int(row.get("is_favorite") or 0)),
        "pinned": bool(int(row.get("is_user_pinned") or 0)),
        "category": row.get("category") or "normal",
        "priority_reason": row.get("priority_reason") or "",
    }


def _decode_attachments(row: dict[str, Any]) -> list[dict[str, Any]]:
    raw = row.get("attachments") or "[]"
    if isinstance(raw, list):
        return [x for x in raw if isinstance(x, dict)]
    try:
        data = json.loads(raw)
        if isinstance(data, list):
            return [x for x in data if isinstance(x, dict)]
    except json.JSONDecodeError:
        return []
    return []


def _resummarize_row(
    row: dict[str, Any],
    atts: list[dict[str, Any]],
    sanitized: str,
    count: int,
    kinds: list[str],
    *,
    use_slm: bool,
) -> dict[str, Any]:
    from modules.ai_engine import CONCISE_STYLE, extract_email
    from modules.classify import classify
    from modules.pipeline import enrich_attachment_summaries

    extraction = extract_email(
        sanitized,
        sender=row.get("sender") or "",
        subject=row.get("subject") or "",
        style="bullet",
        use_slm=use_slm,
        sent_date=row.get("date_received") or "",
    )
    backend = extraction.get("engine_backend") or "heuristic"
    atts = enrich_attachment_summaries(
        atts,
        extraction.get("attachment_notes") or {},
        use_slm=use_slm and backend != "heuristic",
    )
    summary = extraction.get("summary") or ""
    deadline = extraction.get("deadline")
    actions = extraction.get("action_items") or []
    pinned = bool(int(row.get("is_user_pinned") or 0))
    cat, urg, reason = classify(
        sender=row.get("sender") or "",
        subject=row.get("subject") or "",
        body=sanitized,
        urgency=int(extraction.get("urgency_score") or 1),
        pinned=pinned,
    )
    owner = str(row.get("owner_user") or "")
    mailbox = str(row.get("mailbox_user") or "")
    with connect() as conn:
        conn.execute(
            "UPDATE processed_emails SET summary = ?, summary_style = ?, engine_backend = ?, "
            "urgency_score = ?, deadline = ?, action_items = ?, category = ?, priority_reason = ?, "
            "sanitized_body = ?, redaction_count = ?, redaction_audit = ?, attachments = ? "
            "WHERE owner_user = ? AND mailbox_user = ? AND message_id = ?",
            (
                summary,
                CONCISE_STYLE,
                backend,
                urg,
                deadline,
                json.dumps(actions),
                cat,
                reason,
                sanitized,
                count,
                json.dumps(kinds),
                json.dumps(atts),
                owner,
                mailbox,
                row.get("message_id"),
            ),
        )
    row["summary"] = summary
    row["summary_style"] = CONCISE_STYLE
    row["engine_backend"] = backend
    row["urgency_score"] = urg
    row["deadline"] = deadline
    row["action_items"] = json.dumps(actions)
    row["category"] = cat
    row["priority_reason"] = reason
    row["sanitized_body"] = sanitized
    row["attachments"] = json.dumps(atts)
    return row


def refresh_concise_summary(row: dict[str, Any], *, allow_ai: bool = True) -> dict[str, Any]:
    from modules.ai_engine import CONCISE_STYLE, ai_ready, is_concise_summary
    from modules.attachments import (
        EXTRACT_VERSION,
        mail_body_text,
        reextract_from_store,
        text_from_records,
    )
    from modules.security import redact

    atts = _decode_attachments(row)
    scope = attachment_scope(
        str(row.get("owner_user") or ""),
        str(row.get("mailbox_user") or ""),
    )
    needs_att = any(
        int(rec.get("extract_ver") or 0) < EXTRACT_VERSION
        or "No text extractor" in str(rec.get("error") or "")
        or rec.get("needs_password")
        or (allow_ai and rec.get("vision_pending"))
        for rec in atts
    )
    attach_text = ""
    if needs_att:
        attach_text, new_recs = reextract_from_store(
            str(row.get("message_id") or ""), scope=scope
        )
        if new_recs:
            atts = new_recs
    elif atts:
        attach_text = text_from_records(atts)
    body = mail_body_text(row.get("raw_body") or "", row.get("sanitized_body") or "")
    combined = body
    if attach_text:
        combined = f"{body}\n\n[Attachments]\n{attach_text}".strip()
    sanitized, count, kinds = redact(combined)

    backend = (row.get("engine_backend") or "").lower()
    is_ai = backend.startswith(("ollama", "llama"))
    summary_ok = (
        (row.get("summary_style") or "") == CONCISE_STYLE
        and is_ai
        and is_concise_summary(row.get("summary") or "")
    )
    if summary_ok and not needs_att and sanitized == (row.get("sanitized_body") or ""):
        return row

    use_slm = allow_ai and ai_ready()
    if not use_slm and not needs_att and is_concise_summary(row.get("summary") or "") and sanitized == (row.get("sanitized_body") or ""):
        return row
    return _resummarize_row(row, atts, sanitized, count, kinds, use_slm=use_slm)


def apply_attachment_records(
    message_id: str,
    records: list[dict[str, Any]],
    owner_user: str = "",
    mailbox_user: str = "",
) -> dict[str, Any] | None:
    row = get_email(message_id, owner_user=owner_user, mailbox_user=mailbox_user)
    if not row:
        return None
    from modules.ai_engine import ai_ready
    from modules.attachments import mail_body_text, text_from_records
    from modules.security import redact

    attach_text = text_from_records(records)
    body = mail_body_text(row.get("raw_body") or "", row.get("sanitized_body") or "")
    combined = body
    if attach_text:
        combined = f"{body}\n\n[Attachments]\n{attach_text}".strip()
    sanitized, count, kinds = redact(combined)
    return _resummarize_row(row, records, sanitized, count, kinds, use_slm=ai_ready())


def list_stale_ai_emails(
    limit: int = 50,
    owner_user: str | None = None,
    mailbox_user: str | None = None,
) -> list[dict[str, Any]]:
    from modules.ai_engine import CONCISE_STYLE

    if owner_user and mailbox_user == "":
        return []
    clauses = [
        "ifnull(source, 'demo') != 'demo'",
        "(ifnull(engine_backend, '') IN ('', 'heuristic', 'pending') OR ifnull(summary_style, '') != ?)",
    ]
    params: list[Any] = [CONCISE_STYLE]
    if owner_user is not None:
        clauses.append("owner_user = ?")
        params.append(owner_user)
    if mailbox_user is not None:
        clauses.append("mailbox_user = ?")
        params.append(mailbox_user)
    params.append(limit)
    where_sql = " AND ".join(clauses)
    with connect() as conn:
        rows = conn.execute(
            f"""
            SELECT * FROM processed_emails
            WHERE {where_sql}
            ORDER BY
              CASE WHEN category IN ('critical', 'important') THEN 0 ELSE 1 END,
              datetime(date_received) DESC
            LIMIT ?
            """,
            params,
        ).fetchall()
        return [dict(r) for r in rows]


def to_detail(row: dict[str, Any]) -> dict[str, Any]:
    from modules.ai_engine import CONCISE_STYLE

    data = to_heading(row)
    backend = (row.get("engine_backend") or "").lower()
    style = row.get("summary_style") or ""
    decoded_atts = _decode_attachments(row)
    has_pending_vision = any(rec.get("vision_pending") for rec in decoded_atts)
    data["summary"] = row.get("summary") or ""
    data["engine_backend"] = row.get("engine_backend") or "heuristic"
    data["ai_pending"] = (
        backend in {"", "heuristic", "pending"}
        or style != CONCISE_STYLE
        or has_pending_vision
    )
    data["contact_email"] = row.get("contact_email") or ""
    data["contact_phone"] = row.get("contact_phone") or ""
    data["attachments"] = [
        {
            "filename": rec.get("filename") or "file",
            "type": rec.get("type") or "",
            "size": int(rec.get("size") or 0),
            "summary": rec.get("summary") or "",
            "error": rec.get("error") or "",
            "index": i,
            "downloadable": bool(rec.get("stored")),
            "needs_password": bool(rec.get("needs_password")),
        }
        for i, rec in enumerate(decoded_atts)
    ]
    return data


def query_messages(
    folder: str,
    sort: str,
    query: str,
    tz_name: str = "",
    owner_user: str = "",
    mailbox_user: str = "",
) -> list[dict[str, Any]]:
    if owner_user and not mailbox_user:
        return []
    date_from, date_to, terms = parse_search(query)
    out: list[dict[str, Any]] = []
    with connect() as conn:
        sql = (
            "SELECT * FROM processed_emails WHERE owner_user = ? AND mailbox_user = ? "
            "AND ifnull(source, 'demo') != 'demo' "
            "AND lower(ifnull(message_id, '')) NOT LIKE '%focalize.local%' "
            "AND lower(ifnull(message_id, '')) NOT LIKE '%att-test@%' "
            "AND lower(ifnull(sender, '')) NOT LIKE '%ada@college.edu%'"
        )
        params: list[Any] = [owner_user, mailbox_user]
        if folder == "completed":
            sql += " AND acknowledged = 1"
        elif folder == "favorites":
            sql += " AND is_favorite = 1 AND acknowledged = 0"
        elif folder == "priority":
            sql += " AND acknowledged = 0 AND category IN ('important', 'critical')"
        elif folder == "inbox":
            sql += " AND acknowledged = 0"
        sql += " ORDER BY datetime(date_received) DESC, processed_at DESC"
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
    for row in rows:
        if is_sample_row(row):
            continue
        if folder == "priority" and not _is_priority_row(row):
            continue
        day = _date_only(row.get("date_received"), tz_name)
        if date_from and day and day < date_from:
            continue
        if date_to and day and day > date_to:
            continue
        if terms:
            hay = " ".join(
                [
                    row.get("sender") or "",
                    row.get("subject") or "",
                    row.get("summary") or "",
                    row.get("sanitized_body") or "",
                ]
            )
            if not all(_whole_word(hay, t) for t in terms):
                continue
        out.append(row)

    key = (sort or "newest").lower()
    if key in {"oldest", "date-asc"}:
        out.sort(key=lambda r: r.get("date_received") or "")
    elif key in {"sender"}:
        out.sort(key=lambda r: (r.get("sender") or "").lower())
    elif key in {"subject"}:
        out.sort(key=lambda r: (r.get("subject") or "").lower())
    elif key in {"criticality", "urgency"}:
        out.sort(key=lambda r: effective_urgency(r), reverse=True)
    else:
        out.sort(key=lambda r: r.get("date_received") or "", reverse=True)
    return out
