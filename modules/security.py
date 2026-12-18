from __future__ import annotations

import re

_API_KEY = re.compile(
    r"(?i)(api[_-]?key|secret|token)[\s:=]+['\"]?([a-zA-Z0-9_\-]{16,})['\"]?"
)
_PASSWORD = re.compile(
    r"(?i)(password|passwd|pwd)\s*[:=]\s*['\"]?([^\s'\"<>]+)['\"]?"
)
_JWT = re.compile(r"ey[A-Za-z0-9_-]{10,}\.[A-Za-z0-9._-]{10,}\.[A-Za-z0-9._-]{10,}")
_CARD_GROUPED = re.compile(r"\b(?:\d{4}[ -]){3}\d{4}\b")
_CARD_COMPACT = re.compile(r"\b\d{13,19}\b")
_OTP_CANDIDATE = re.compile(r"\b\d{4,8}\b")
_OTP_HINT = re.compile(
    r"otp|verification|one[\s-]?time|passcode|auth(?:entication)?\s*code|"
    r"login\s*code|security\s*code",
    re.IGNORECASE,
)
_YEAR = re.compile(r"^(?:19|20)\d{2}$")
_CARD_HINT = re.compile(
    r"card|visa|mastercard|amex|cvv|pan|billing|payment",
    re.IGNORECASE,
)
_OTP_WINDOW = 96


def _luhn_ok(digits: str) -> bool:
    if not digits.isdigit() or not (13 <= len(digits) <= 19):
        return False
    total = 0
    reverse = digits[::-1]
    for i, ch in enumerate(reverse):
        n = ord(ch) - 48
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def _looks_like_card(raw: str, haystack: str, start: int, end: int) -> bool:
    digits = re.sub(r"\D", "", raw)
    if not _luhn_ok(digits):
        return False
    has_sep = bool(re.search(r"[ -]", raw))
    ctx = haystack[max(0, start - 48) : min(len(haystack), end + 48)]
    return has_sep or bool(_CARD_HINT.search(ctx))


def _otp_in_window(text: str, start: int, end: int, value: str) -> bool:
    if _YEAR.fullmatch(value):
        return False
    if value in {"0000", "0001"} or set(value) == {"0"}:
        return False
    if start > 0 and text[start - 1] in "+-":
        return False
    ctx = text[max(0, start - _OTP_WINDOW) : min(len(text), end + _OTP_WINDOW)]
    return bool(_OTP_HINT.search(ctx))


def redact(text: str) -> tuple[str, int, list[str]]:
    """Mask secrets in RAM. Returns sanitized text, count, and tag kinds."""
    if not text:
        return "", 0, []
    kinds: list[str] = []

    def sub(pattern: re.Pattern[str], tag: str, src: str) -> str:
        def repl(_match: re.Match[str]) -> str:
            kinds.append(tag)
            return tag

        return pattern.sub(repl, src)

    out = sub(_API_KEY, "[REDACTED_API_KEY]", text)
    out = sub(_PASSWORD, "[REDACTED_PASSWORD]", out)
    out = sub(_JWT, "[REDACTED_JWT]", out)

    def card_repl(match: re.Match[str]) -> str:
        if _looks_like_card(match.group(0), out, match.start(), match.end()):
            kinds.append("[REDACTED_CARD]")
            return "[REDACTED_CARD]"
        return match.group(0)

    out = _CARD_GROUPED.sub(card_repl, out)
    out = _CARD_COMPACT.sub(card_repl, out)

    pieces: list[str] = []
    last = 0
    for match in _OTP_CANDIDATE.finditer(out):
        if _otp_in_window(out, match.start(), match.end(), match.group(0)):
            pieces.append(out[last : match.start()])
            pieces.append("[REDACTED_OTP_CODE]")
            kinds.append("[REDACTED_OTP_CODE]")
            last = match.end()
    pieces.append(out[last:])
    sanitized = "".join(pieces)
    return sanitized, len(kinds), kinds
