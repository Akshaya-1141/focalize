from __future__ import annotations

import re
from email.utils import parseaddr

_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_PHONE = re.compile(
    r"(?:(?:\+|00)[1-9]\d{0,3}[\s\-.]*)?(?:\(?\d{2,5}\)?[\s\-.]*)?\d(?:[\s\-.]*\d){8,14}"
)
_NOREPLY = re.compile(
    r"no-?reply|do-?not-?reply|donotreply|notifications?@|mailer-daemon|bounce@",
    re.I,
)


def header_email(value: str) -> str:
    _name, addr = parseaddr(value or "")
    addr = (addr or "").strip()
    return addr if "@" in addr else ""


def _clean_phone(raw: str) -> str:
    digits = re.sub(r"\D", "", raw)
    if digits.startswith("00"):
        digits = digits[2:]
    if len(digits) < 10 or len(digits) > 15:
        return ""
    if len(digits) == 10 and digits[0] not in "6789":
        return ""
    if raw.strip().startswith("+") or digits.startswith("91") and len(digits) == 12:
        return "+" + digits
    return digits


def _emails_in(text: str) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for match in _EMAIL.finditer(text or ""):
        addr = match.group(0).strip(".,;:<>")
        key = addr.lower()
        if key in seen:
            continue
        seen.add(key)
        found.append(addr)
    return found


def _phones_in(text: str) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for match in _PHONE.finditer(text or ""):
        phone = _clean_phone(match.group(0))
        if not phone or phone in seen:
            continue
        seen.add(phone)
        found.append(phone)
    return found


def extract_contact(*, sender: str, reply_to: str, body: str) -> dict[str, str]:
    reply = header_email(reply_to)
    from_addr = header_email(sender)
    email = ""
    if reply and not _NOREPLY.search(reply):
        email = reply
    elif from_addr and not _NOREPLY.search(from_addr):
        email = from_addr
    else:
        for addr in _emails_in(f"{reply_to}\n{sender}\n{body}"):
            if _NOREPLY.search(addr):
                continue
            email = addr
            break
        if not email:
            email = reply or from_addr or ""

    phones = _phones_in(body)
    phone = phones[0] if phones else ""
    return {"email": email, "phone": phone}
