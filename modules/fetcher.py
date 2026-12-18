from __future__ import annotations

import email
import imaplib
import socket
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from email.header import decode_header, make_header
from email.message import Message
from email.utils import parsedate_to_datetime
from typing import Any

from modules.attachments import clean_mail_text, html_to_text, looks_like_html

IMAP_PRESETS = {
    "Gmail": ("imap.gmail.com", 993),
    "Outlook": ("outlook.office365.com", 993),
    "Yahoo": ("imap.mail.yahoo.com", 993),
}

ProgressFn = Callable[[str, int, int, str], None]


@dataclass
class ParsedMail:
    message_id: str
    sender: str
    subject: str
    date_received: str
    body: str
    reply_to: str = ""
    attachment_text: str = ""
    attachments: list[dict[str, Any]] = field(default_factory=list)


def decode_mime(value: str | None) -> str:
    if not value:
        return ""
    try:
        return str(make_header(decode_header(value)))
    except Exception:
        return value


def _choose_richer_body(plain_text: str, html_text: str) -> str:
    if not plain_text:
        return html_text
    if not html_text:
        return plain_text
    low_plain = plain_text.lower()
    if (
        len(plain_text) < 180
        or "view this email" in low_plain
        or "enable html" in low_plain
        or "html viewer" in low_plain
    ) and len(html_text) > len(plain_text) * 1.4:
        return html_text
    if len(html_text) > len(plain_text) * 1.8 and "|" in html_text and "|" not in plain_text:
        return html_text
    return plain_text


def extract_body(msg: Message) -> str:
    if msg.is_multipart():
        plain_parts: list[str] = []
        html_parts: list[str] = []
        for part in msg.walk():
            ctype = part.get_content_type()
            disp = str(part.get("Content-Disposition") or "")
            if "attachment" in disp.lower() or part.get_filename():
                continue
            payload = part.get_payload(decode=True)
            if payload is None:
                continue
            charset = part.get_content_charset() or "utf-8"
            try:
                text = payload.decode(charset, errors="replace")
            except LookupError:
                text = payload.decode("utf-8", errors="replace")
            if ctype == "text/plain":
                cleaned = html_to_text(text) if looks_like_html(text) else clean_mail_text(text)
                if cleaned:
                    plain_parts.append(cleaned)
            elif ctype == "text/html":
                cleaned = html_to_text(text)
                if cleaned:
                    html_parts.append(cleaned)
        plain_joined = "\n\n".join(plain_parts).strip()
        html_joined = "\n\n".join(html_parts).strip()
        return _choose_richer_body(plain_joined, html_joined)
    payload = msg.get_payload(decode=True)
    if payload is None:
        raw = str(msg.get_payload() or "")
        return html_to_text(raw) if looks_like_html(raw) else clean_mail_text(raw)
    charset = msg.get_content_charset() or "utf-8"
    try:
        text = payload.decode(charset, errors="replace")
    except LookupError:
        text = payload.decode("utf-8", errors="replace")
    if msg.get_content_type() == "text/html" or looks_like_html(text):
        return html_to_text(text)
    return clean_mail_text(text)


def parse_message(
    msg: Message,
    *,
    scope: str = "",
    defer_vision: bool = False,
) -> ParsedMail:
    message_id = (msg.get("Message-ID") or "").strip() or _synthetic_id(msg)
    date_raw = msg.get("Date")
    try:
        dt = parsedate_to_datetime(date_raw) if date_raw else datetime.utcnow()
        date_received = dt.isoformat()
    except Exception:
        date_received = str(date_raw or "")
    from modules.attachments import extract_attachments

    attachment_text, attachments = extract_attachments(
        msg,
        message_id,
        scope=scope,
        defer_vision=defer_vision,
    )
    return ParsedMail(
        message_id=message_id,
        sender=decode_mime(msg.get("From")),
        subject=decode_mime(msg.get("Subject")),
        date_received=date_received,
        body=extract_body(msg),
        reply_to=decode_mime(msg.get("Reply-To")),
        attachment_text=attachment_text,
        attachments=attachments,
    )


def _synthetic_id(msg: Message) -> str:
    basis = f"{msg.get('From')}|{msg.get('Subject')}|{msg.get('Date')}"
    return f"<synthetic-{abs(hash(basis))}@mail.local>"


def parse_eml_bytes(
    raw: bytes,
    *,
    scope: str = "",
    defer_vision: bool = False,
) -> ParsedMail:
    return parse_message(
        email.message_from_bytes(raw),
        scope=scope,
        defer_vision=defer_vision,
    )


def open_mailbox(
    host: str,
    port: int,
    username: str,
    password: str,
    *,
    retries: int = 3,
) -> imaplib.IMAP4_SSL:
    last_exc: Exception | None = None
    attempts = max(1, int(retries))
    for attempt in range(attempts):
        try:
            mailbox = imaplib.IMAP4_SSL(host, int(port), timeout=15)
            mailbox.login(username, password)
            mailbox.select("INBOX")
            return mailbox
        except imaplib.IMAP4.error:
            raise
        except (socket.gaierror, TimeoutError, ConnectionError, OSError) as exc:
            last_exc = exc
            if attempt + 1 < attempts:
                time.sleep(0.8 * (attempt + 1))
    assert last_exc is not None
    raise last_exc


def verify_login(
    host: str,
    port: int,
    username: str,
    password: str,
    *,
    retries: int = 2,
) -> None:
    box = open_mailbox(host, port, username, password, retries=retries)
    try:
        box.logout()
    except Exception:
        pass


def _progress(cb: ProgressFn | None, phase: str, current: int, total: int, detail: str) -> None:
    if cb:
        cb(phase, current, total, detail)


def fetch_imap(
    host: str,
    port: int,
    username: str,
    password: str,
    *,
    skip_ids: set[str],
    installed_at: str = "",
    manual_limit: int | None = None,
    on_progress: ProgressFn | None = None,
    mailbox: imaplib.IMAP4_SSL | None = None,
    scope: str = "",
    defer_vision: bool = False,
    on_mail: Callable[[ParsedMail], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> tuple[list[ParsedMail], int, int]:
    del installed_at
    owned = mailbox is None
    if owned:
        _progress(on_progress, "connecting", 0, 0, "Signing in to mailbox")
        mailbox = open_mailbox(host, port, username, password)
    assert mailbox is not None
    try:
        _progress(on_progress, "listing", 0, 0, "Listing inbox")
        status, data = mailbox.search(None, "ALL")
        if status != "OK":
            return [], 0, 0
        ids = (data[0] or b"").split()
        inbox_total = len(ids)
        newest_first = list(reversed(ids))
        if manual_limit:
            newest_first = newest_first[: int(manual_limit)]
        to_fetch: list[bytes] = []
        skipped = 0
        if skip_ids:
            scan_total = len(newest_first)
            for i, uid in enumerate(newest_first, start=1):
                if should_stop and should_stop():
                    return [], inbox_total, skipped
                if i == 1 or i % 25 == 0 or i == scan_total:
                    _progress(on_progress, "listing", i, scan_total, "Skipping mail already stored")
                status, header_data = mailbox.fetch(
                    uid, "(BODY.PEEK[HEADER.FIELDS (MESSAGE-ID)])"
                )
                if status != "OK" or not header_data or not header_data[0]:
                    continue
                header_bytes = header_data[0][1] if isinstance(header_data[0], tuple) else b""
                header_msg = email.message_from_bytes(header_bytes)
                message_id = (header_msg.get("Message-ID") or "").strip()
                if message_id and message_id in skip_ids:
                    skipped += 1
                    continue
                to_fetch.append(uid)
        else:
            to_fetch = list(newest_first)
        results: list[ParsedMail] = []
        total = len(to_fetch)
        for i, uid in enumerate(to_fetch, start=1):
            if should_stop and should_stop():
                break
            _progress(on_progress, "fetching", i, total, f"Downloading {i} of {total}")
            status, body_data = mailbox.fetch(uid, "(RFC822)")
            if status != "OK" or not body_data or not body_data[0]:
                continue
            raw = body_data[0][1] if isinstance(body_data[0], tuple) else b""
            try:
                parsed = parse_eml_bytes(raw, scope=scope, defer_vision=defer_vision)
            except Exception as exc:
                print(f"[focalize] skipping unreadable message uid={uid!r}: {exc}")
                continue
            results.append(parsed)
            if on_mail is not None:
                on_mail(parsed)
        return results, inbox_total, skipped
    finally:
        if owned:
            try:
                mailbox.logout()
            except Exception:
                pass
