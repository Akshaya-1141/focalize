from __future__ import annotations

import hashlib
from datetime import datetime, timezone


def build_ics(
    *,
    summary: str,
    description: str,
    deadline: str,
    uid_seed: str,
    reminder_minutes: int = 30,
) -> bytes:
    day = deadline.replace("-", "")
    if len(day) != 8 or not day.isdigit():
        raise ValueError("deadline must be YYYY-MM-DD")
    now = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    uid = hashlib.sha1(uid_seed.encode("utf-8")).hexdigest() + "@focalize.local"
    summary_esc = _esc(summary)
    desc_esc = _esc(description)
    payload = (
        "BEGIN:VCALENDAR\r\n"
        "VERSION:2.0\r\n"
        "PRODID:-//Focalize//Offline Triage//EN\r\n"
        "CALSCALE:GREGORIAN\r\n"
        "METHOD:PUBLISH\r\n"
        "BEGIN:VEVENT\r\n"
        f"UID:{uid}\r\n"
        f"DTSTAMP:{now}\r\n"
        f"DTSTART;VALUE=DATE:{day}\r\n"
        f"DTEND;VALUE=DATE:{day}\r\n"
        f"SUMMARY:{summary_esc}\r\n"
        f"DESCRIPTION:{desc_esc}\r\n"
        "BEGIN:VALARM\r\n"
        "ACTION:DISPLAY\r\n"
        f"DESCRIPTION:{summary_esc}\r\n"
        f"TRIGGER:-PT{max(1, int(reminder_minutes))}M\r\n"
        "END:VALARM\r\n"
        "END:VEVENT\r\n"
        "END:VCALENDAR\r\n"
    )
    return payload.encode("utf-8")


def _esc(value: str) -> str:
    return (
        (value or "")
        .replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\n", "\\n")
    )
