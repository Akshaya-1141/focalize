from __future__ import annotations

import base64
import io
import json
import os
import re
import socket
import time
from datetime import datetime
from email.utils import parsedate_to_datetime
from typing import Any

import json_repair

from modules.attachments import clean_for_ai, clean_mail_text
from modules.security import redact

OLLAMA_HOST = "127.0.0.1"
OLLAMA_PORT = 11434
CONCISE_STYLE = "briefing-v6"

_SINGLE_PASS_CHARS = 24_000
_CHUNK_CHARS = 22_000
_MAX_CHUNKS = 6

_OLLAMA_CACHE_TTL = 20.0
_ollama_cache_ts: float = 0.0
_ollama_cache_models: list[dict[str, Any]] = []
_FAILED_MODELS: set[str] = set()

_TEXT_PREFERENCE = (
    "qwen2.5:7b",
    "llama3.1",
    "qwen3",
    "qwen2.5",
    "gemma3:12b",
    "gemma3:4b",
    "mistral",
    "qwen2.5vl",
    "llama3.2",
    "gemma2",
)
_VISION_PREFERENCE = (
    "qwen2.5vl",
    "qwen3-vl",
    "llama3.2-vision",
    "minicpm-v",
    "gemma3",
    "granite3.2-vision",
    "llava",
    "moondream",
)

JSON_SCHEMA_HINT = """Return ONLY valid JSON matching this exact schema (use abstract placeholders, never invent facts):
{
  "about": "1-2 crisp sentences on what this email is about and why it matters (plus concise '• ' bullets ONLY for distinct extra takeaways from long emails or attachments)",
  "actions": ["<only concrete required user actions not stated verbatim in about, or [] if none>"],
  "facts": ["<Short Label> — <exact new value not already stated in about or actions>"],
  "urgency_score": 1,
  "deadline": "YYYY-MM-DD or null",
  "attachment_notes": {
    "<exact filename>": "<1-2 concise sentences citing specific numbers, dates, amounts, and findings from that file>"
  }
}

Strict quality and ZERO-REPETITION rules:
- NEVER repeat the same information across "about", "actions", and "facts" in different words. Put each piece of information in ONE best section and leave it out of the others.
- Use "about" ONLY for high-level context and key takeaways (never start with "This email is about" or "You received this email", and omit imperative instructions that belong in "actions").
- Use "actions" ONLY when the reader genuinely must do something (pay, reply, confirm, attend, change password, submit). Return [] for informational notices, promos, digests, receipts, or already-completed notifications.
- Use "facts" ONLY for concrete new "Label — Value" metadata (Deadline, Due date, Amount, Balance, Invoice, Schedule, Location, Account, Code, Reference, Contact) NOT already written in "about" or "actions". Return [] if nothing new remains. NEVER output "None provided", "None specified", "null", or "[]".
- Use ONLY facts, dates, amounts, names, and tasks explicitly present in the email or [Attachments]. Preserve existing bracketed redaction tokens verbatim if present, and never invent redaction placeholders.
- Remove ALL useless text: greetings, sign-offs, disclaimers, tracking links, unsubscribe footers, "Sent" timestamps, and raw ISO timestamps (format human dates like "DD Mon YYYY").
- urgency_score: integer 1 (promo/newsletter/OTP/FYI) to 5 (critical deadline, payment due, urgent action).
- deadline: earliest upcoming due date as "YYYY-MM-DD" if explicitly present, else null."""


def ollama_available(timeout: float = 0.4) -> bool:
    try:
        with socket.create_connection((OLLAMA_HOST, OLLAMA_PORT), timeout=timeout):
            return True
    except OSError:
        return False


def _discover_ollama_models(force: bool = False) -> tuple[list[str], list[str]]:
    """Return (text_models, vision_models) for local working Ollama models."""
    global _ollama_cache_ts, _ollama_cache_models
    now = time.monotonic()
    if force or (now - _ollama_cache_ts) > _OLLAMA_CACHE_TTL:
        models: list[dict[str, Any]] = []
        ok = False
        if ollama_available(timeout=1.0):
            try:
                import requests

                resp = requests.get(f"http://{OLLAMA_HOST}:{OLLAMA_PORT}/api/tags", timeout=3.0)
                if resp.status_code == 200:
                    models = [
                        m
                        for m in (resp.json().get("models") or [])
                        if isinstance(m, dict)
                    ]
                    ok = True
            except Exception:
                models = []
        if ok or not _ollama_cache_models:
            _ollama_cache_models = models
        _ollama_cache_ts = now if ok else (now - _OLLAMA_CACHE_TTL + 2.0)

    local_models: list[dict[str, Any]] = []
    for entry in _ollama_cache_models:
        name = str(entry.get("name") or entry.get("model") or "").strip()
        if not name or name in _FAILED_MODELS:
            continue
        if name.endswith(":cloud") or entry.get("remote_host"):
            continue
        local_models.append(entry)

    def _score(name: str, prefs: tuple[str, ...]) -> tuple[int, int, str]:
        low = name.lower()
        pref_rank = len(prefs)
        for idx, prefix in enumerate(prefs):
            if low.startswith(prefix):
                pref_rank = idx
                break
        # Prefer larger parameter count when tied on prefix (e.g. 8b over 2b)
        size_bonus = 0
        m = re.search(r":(\d+(?:\.\d+)?)b\b", low)
        if m:
            size_bonus = -int(float(m.group(1)) * 10)
        return (pref_rank, size_bonus, low)

    text_candidates: list[str] = []
    vision_candidates: list[str] = []
    for entry in local_models:
        name = str(entry.get("name") or entry.get("model") or "").strip()
        caps = [str(c).lower() for c in (entry.get("capabilities") or [])]
        low = name.lower()
        is_vision = "vision" in caps or any(v in low for v in _VISION_PREFERENCE)
        if is_vision:
            vision_candidates.append(name)
        if not caps or "completion" in caps:
            text_candidates.append(name)

    text_candidates.sort(key=lambda n: _score(n, _TEXT_PREFERENCE))
    vision_candidates.sort(key=lambda n: _score(n, _VISION_PREFERENCE))

    env_text = (os.environ.get("FOCALIZE_OLLAMA_MODEL") or "").strip()
    if env_text and env_text not in _FAILED_MODELS:
        text_candidates = [env_text] + [m for m in text_candidates if m != env_text]
    env_vis = (os.environ.get("FOCALIZE_OLLAMA_VISION_MODEL") or "").strip()
    if env_vis and env_vis not in _FAILED_MODELS:
        vision_candidates = [env_vis] + [m for m in vision_candidates if m != env_vis]

    return text_candidates, vision_candidates


def format_sent_display(raw: str) -> str:
    text = (raw or "").strip()
    if not text:
        return ""
    if "T" not in text and re.search(r"[A-Za-z]", text) and not re.search(r"[+-]\d{2}:\d{2}$", text):
        return text
    dt: datetime | None = None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        try:
            dt = parsedate_to_datetime(text)
        except Exception:
            dt = None
    if dt is None:
        return text
    if dt.tzinfo is not None:
        dt = dt.astimezone()
    return f"{dt.day} {dt.strftime('%b %Y, %H:%M')}"


def _build_prompt(sanitized: str, sender: str, subject: str, sent_date: str = "") -> str:
    sent_line = f"Sent (for context only, do not output): {format_sent_display(sent_date) or sent_date}\n" if sent_date else ""
    return (
        "You are an intelligent, concise on-device email briefing assistant.\n"
        "Read the ENTIRE email and ALL attachments, discard every bit of noise/fluff, "
        "and produce a crisp briefing with zero repetition across sections.\n"
        "Preserve any existing bracketed [REDACTED_...] tokens verbatim if present; never invent them.\n"
        "Do not invent facts, contacts, deadlines, actions, or amounts.\n\n"
        f"{JSON_SCHEMA_HINT}\n\n"
        f"From: {sender}\n"
        f"Subject: {subject}\n"
        f"{sent_line}\n"
        f"EMAIL CONTENT & ATTACHMENTS:\n{sanitized}"
    )


_AMOUNT = (
    r"(?:\d{1,3}(?:,\d{2,3})+(?:\.\d{2})?|\d{1,3}(?:,\d{3})+(?:\.\d{2})?|"
    r"\d{3,}(?:\.\d{2})?|\d+\.\d{2})"
)
_MONEY = re.compile(
    rf"(?:(?:₹|rs\.?|inr|usd|eur|gbp|\$|€|£)\s*{_AMOUNT}|{_AMOUNT}\s*(?:inr|rs\.?)|\d+\.\d{{2}})",
    re.I,
)
_MONEY_CONTEXT = (
    "invoice",
    "payment",
    "paid",
    "amount",
    "fee",
    "refund",
    "pay",
    "statement",
    "balance",
    "debit",
    "credit",
    "outstanding",
    "billing",
    "total due",
    "closing",
    "opening",
    "prize",
)
_DATE = re.compile(
    r"\b(?:20\d{2}-\d{2}-\d{2}|\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+20\d{2})\b",
    re.I,
)
_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'])")
_SKIP_FACT = (
    "unsubscribe",
    "view this email",
    "view in browser",
    "manage preferences",
    "update your preferences",
    "privacy policy",
    "all rights reserved",
    "click here to unsubscribe",
    "you are receiving this",
    "if you no longer",
    "this message was sent",
    "this email was sent",
    "do not reply",
    "please do not reply",
    "confidential",
    "intended solely",
    "copyright",
    "powered by",
    "sent from my",
    "add us to your",
    "download the app",
    "get it on",
    "mailed-by",
    "no-reply",
    "noreply",
    "see what's new since",
    "just in!",
    "look funky",
    "view it in browser",
    "whatsapp chat",
    "to ensure delivery",
    "system-generated",
    "this is a system-generated",
    "please do not pay any money",
    "we recommend that you visit",
    "please find attached",
    "please find the attached",
    "see attached",
    "kindly find attached",
    "check out these new arrivals",
)
_ASK_KEYS = (
    "kindly",
    "need you",
    "action required",
    "rsvp",
    "please confirm",
    "please submit",
    "please review",
    "please pay",
    "please reply",
    "please attend",
    "kindly reply",
    "reply by",
    "need a reply",
    "bring your",
    "pay now",
    "pay the",
    "pay by",
    "review the",
    "arrange payment",
    "make payment",
    "ensure payment",
)
_LABEL = re.compile(
    r"^(?:\*{1,2}|#{1,4}\s*)?(About|Action|Facts|Who|Why it matters|Asks|Dates|Reply to|Attachments|Sender|Subject|Summary|Deadline|Event|Sent)\s*:?\s*(.*)$",
    re.I,
)
_SIGN_OFF = re.compile(
    r"^(thanks|thank you|regards|best|sincerely|cheers|warm regards|best regards|kind regards)\b",
    re.I,
)
_GREETING = re.compile(r"^(hi|hello|hey|dear)\b", re.I)


def _split_sentences(text: str) -> list[str]:
    blob = " ".join((text or "").split())
    if not blob:
        return []
    parts = _SENT_SPLIT.split(blob)
    return [p.strip() for p in parts if p.strip()]


def _as_sentence(text: str) -> str:
    text = " ".join((text or "").split()).strip(" -•\t")
    if not text:
        return ""
    if text[0].islower():
        text = text[0].upper() + text[1:]
    text = re.sub(r"[.…]+$", "", text).strip()
    if text and text[-1] not in ".!?":
        text += "."
    return text


def _strip_greeting(line: str) -> str:
    return re.sub(
        r"^(?:hi|hello|hey|dear)[^,.]*[,.]?\s*",
        "",
        line.strip(),
        flags=re.I,
    ).strip()


def _is_filler(line: str) -> bool:
    text = (line or "").strip(" -•\t")
    low = text.lower()
    if not text:
        return True
    if text.startswith("http") or text.startswith("www."):
        return True
    if text.startswith("<") and (text.endswith(">") or text.startswith("<meta") or text.startswith("<!")):
        return True
    if re.match(r"^--+\s*$", text):
        return True
    if any(s in low for s in _SKIP_FACT):
        return True
    if _SIGN_OFF.match(low):
        return True
    if re.match(r"^reply to\b", low) and "@" in low:
        return True
    if _GREETING.match(low) and len(text.split()) < 8:
        return True
    return False


def _complete_text(value: str, limit: int = 900) -> str:
    """Keep whole sentences only. Never ellipsis-trim mid-sentence."""
    text = " ".join((value or "").split())
    if not text:
        return ""
    sentences = _split_sentences(text) or [text]
    kept: list[str] = []
    n = 0
    for sent in sentences:
        extra = len(sent) + (1 if kept else 0)
        if kept and n + extra > limit:
            break
        kept.append(sent)
        n += extra
        if n >= limit:
            break
    return " ".join(kept)


def _human_date_token(token: str) -> str:
    token = (token or "").strip()
    iso = re.match(r"(20\d{2})-(\d{2})-(\d{2})$", token)
    if iso:
        dt = datetime(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)))
        return f"{dt.day} {dt.strftime('%b %Y')}"
    display = format_sent_display(token)
    return display or token


def _attachment_blocks(sanitized: str) -> list[tuple[str, str]]:
    if "[Attachments]" not in sanitized:
        return []
    after = sanitized.split("[Attachments]", 1)[1].strip()
    blocks: list[tuple[str, str]] = []
    current_name = ""
    current_lines: list[str] = []

    def flush() -> None:
        if not current_name:
            return
        body = " ".join(ln.strip() for ln in current_lines if ln.strip())
        blocks.append((current_name, body))

    for raw in after.splitlines():
        line = raw.strip()
        if line.startswith("### "):
            flush()
            current_name = line[4:].strip()
            current_lines = []
            continue
        if not current_name and ":" in line:
            name, rest = line.split(":", 1)
            blocks.append((name.strip(), rest.strip()))
            continue
        if current_name:
            current_lines.append(line)
    flush()
    return blocks[:16]


def _attachment_note(sanitized: str) -> str:
    notes: list[str] = []
    for name, body in _attachment_blocks(sanitized):
        analysis = _complete_text(body or "Attached file.", 280) or "Attached file."
        notes.append(f"{name.strip()} — {_as_sentence(analysis).rstrip('.')}")
    return "\n".join(notes) if notes else "None"


def _date_kind(token: str, text: str) -> str:
    low = text.lower()
    needle = token.lower()
    idx = low.find(needle)
    window = low[max(0, idx - 90) : idx + len(needle) + 90] if idx >= 0 else low
    if any(
        k in window
        for k in ("deadline", "due ", "due:", "submit by", "last date", "pay by", "by the", " by ")
    ):
        return "Deadline"
    if any(
        k in window
        for k in ("meeting", "viva", "event", "interview", "webinar", "call at", "schedule", "session")
    ):
        return "Event"
    return "Deadline" if "deadline" in low else "Event"


def _date_what(token: str, text: str, role: str) -> str:
    sources = [text.split("[Attachments]", 1)[0]]
    sources.extend(block for _name, block in _attachment_blocks(text))
    for body in sources:
        for sent in _split_sentences((body or "").replace("\n", ". ")):
            if token.lower() not in sent.lower():
                continue
            cleaned = re.sub(re.escape(token), "", sent, flags=re.I)
            cleaned = re.sub(r"\s+", " ", cleaned).strip(" .;:-")
            cleaned = re.sub(r"\b(?:by|on|for|at|before)\s*$", "", cleaned, flags=re.I)
            cleaned = cleaned.strip(" .;:-")
            if len(cleaned.split()) >= 3:
                what = _as_sentence(_complete_text(cleaned, 140)).rstrip(".")
                if what.lower().startswith("dtstart") or what.lower().startswith("dtend"):
                    return "session in the attached calendar file"
                return what
    defaults = {
        "Deadline": "due date in this mail",
        "Event": "meeting or event in this mail",
    }
    return defaults.get(role, "mentioned in this mail")


def _asks(sanitized: str) -> str:
    body = sanitized.split("[Attachments]", 1)[0]
    found: list[str] = []
    for raw in body.splitlines():
        line = _strip_greeting(raw.strip(" -•\t"))
        if _is_filler(line):
            continue
        low = line.lower()
        if any(k in low for k in _ASK_KEYS):
            sent = _as_sentence(_complete_text(line, 180))
            if sent and sent not in found:
                found.append(sent)
        if len(found) >= 4:
            break
    if not found:
        for sent in _split_sentences(body.replace("\n", ". ")):
            if _is_filler(sent):
                continue
            low = sent.lower()
            if any(k in low for k in _ASK_KEYS):
                item = _as_sentence(_complete_text(sent, 180))
                if item and item not in found:
                    found.append(item)
            if len(found) >= 3:
                break
    if len(found) < 3:
        for _name, att in _attachment_blocks(sanitized):
            for sent in _split_sentences(att.replace("\n", ". ")):
                if _is_filler(sent):
                    continue
                low = sent.lower()
                if any(k in low for k in _ASK_KEYS):
                    item = _as_sentence(_complete_text(sent, 180))
                    if item and item not in found:
                        found.append(item)
                if len(found) >= 3:
                    break
            if len(found) >= 3:
                break
    return "\n".join(found) if found else "None"


def _about(sanitized: str, subject: str, money: list[str]) -> str:
    body = sanitized.split("[Attachments]", 1)[0]
    picked: list[str] = []
    subj = " ".join((subject or "").split()).strip()
    if subj and not _is_filler(subj):
        picked.append(_as_sentence(subj))
    for raw in body.splitlines():
        line = _strip_greeting(raw.strip(" -•\t"))
        if _is_filler(line):
            continue
        for sent in _split_sentences(line) or ([line] if len(line.split()) >= 3 else []):
            if _is_filler(sent) or len(sent.split()) < 3:
                continue
            item = _as_sentence(sent)
            if subj and item.lower().rstrip(".") == subj.lower().rstrip("."):
                continue
            picked.append(item)
            break
        if len(picked) >= 2:
            break
    if len(picked) < 2:
        for _name, att in _attachment_blocks(sanitized):
            for sent in _split_sentences(att.replace("\n", ". ")):
                if _is_filler(sent) or len(sent.split()) < 5:
                    continue
                item = _as_sentence(sent)
                if item not in picked:
                    picked.append(item)
                    break
            if len(picked) >= 2:
                break
    text = " ".join(picked)
    del money
    if len(text.split()) < 4:
        att_bits = " ".join(chunk for _n, chunk in _attachment_blocks(sanitized) if chunk)
        usable = [
            w
            for w in (att_bits or body).split()
            if w.lower() not in {"unsubscribe", "http", "https"} and not w.startswith("http")
        ]
        text = _as_sentence(" ".join(usable[:40])) or _as_sentence(subj) or "No usable body."
    return _complete_text(text, 320)


def _date_facts(sanitized: str, deadline: str | None) -> list[str]:
    lines: list[str] = []
    seen_human: set[str] = set()
    dates = list(dict.fromkeys(_DATE.findall(sanitized)))
    if deadline and deadline not in dates:
        dates.insert(0, deadline)
    for token in dates[:5]:
        role = _date_kind(token, sanitized)
        human = _human_date_token(token)
        if human.lower() in seen_human:
            continue
        what = _date_what(token, sanitized, role)
        line = f"{role} — {human} — {what}"
        if line not in lines:
            lines.append(line)
            seen_human.add(human.lower())
    return lines


def _facts_block(sanitized: str, deadline: str | None, money: list[str]) -> str:
    lines = _date_facts(sanitized, deadline)
    blob = sanitized.lower()
    money_ok = any(k in blob for k in _MONEY_CONTEXT)
    if money_ok:
        seen_amt: set[str] = set()
        for amount in money:
            key = re.sub(r"\D", "", amount)
            if not key or key in seen_amt:
                continue
            seen_amt.add(key)
            line = f"Amount — {amount}"
            if line not in lines:
                lines.append(line)
            if len(seen_amt) >= 4:
                break
    notes = _attachment_note(sanitized)
    if notes.strip().lower() != "none":
        for raw in notes.splitlines():
            note = raw.strip()
            if not note:
                continue
            if "password" in note.lower() and "protect" in note.lower():
                continue
            if "password-required" in note.lower():
                continue
            lines.append(f"File — {note}")
    return "\n".join(lines) if lines else "None"


def _field_block(label: str, value: str) -> list[str]:
    text = (value or "").strip() or "None"
    parts = text.splitlines()
    out = [f"{label}: {parts[0]}"]
    out.extend(parts[1:])
    return out


def _strip_fact_dates_from_about(
    about_lines: list[str], sanitized: str, deadline: str | None
) -> list[str]:
    tokens = list(dict.fromkeys(_DATE.findall(sanitized)))
    if deadline and deadline not in tokens:
        tokens.insert(0, deadline)
    if not tokens:
        return about_lines
    out: list[str] = []
    for line in about_lines:
        cur = line
        for tok in tokens[:5]:
            cur = re.sub(
                rf"\s*(?:,\s*)?(?:scheduled\s+for|due(?:\s+(?:on|by))?|starting\s+on|on|by|for|before|after)?\s*\b{re.escape(tok)}\b",
                "",
                cur,
                flags=re.I,
            )
        cur = re.sub(r"\s+([.,;:])", r"\1", cur)
        cur = re.sub(r"\s{2,}", " ", cur).strip()
        if len(cur.split()) >= 3:
            out.append(cur)
        else:
            out.append(line)
    return out


def _content_facts(
    sanitized: str,
    sender: str,
    subject: str,
    deadline: str | None,
    sent_date: str = "",
    asks: str = "",
) -> str:
    del sender, sent_date
    money: list[str] = []
    seen_amt: set[str] = set()
    for match in _MONEY.finditer(sanitized):
        raw = match.group(0).strip()
        digits = re.sub(r"\D", "", raw)
        if not digits or digits in seen_amt:
            continue
        seen_amt.add(digits)
        money.append(raw)
    asks_text = asks or _asks(sanitized)
    about_lines = _clean_section_lines(_about(sanitized, subject, money))
    about_lines = _strip_fact_dates_from_about(about_lines, sanitized, deadline)
    action_lines = (
        []
        if asks_text.strip().lower() == "none"
        else _clean_section_lines(asks_text, allow_bullets=True)
    )
    facts_raw = _facts_block(sanitized, deadline, money)
    facts_lines = (
        []
        if facts_raw.strip().lower() == "none"
        else _clean_section_lines(facts_raw, allow_bullets=True)
    )
    about_blob = " ".join(re.sub(r"^•\s+", "", x) for x in about_lines)
    compact_facts: list[str] = []
    for item in facts_lines:
        plain = re.sub(r"^•\s+", "", item).strip()
        parts = [p.strip() for p in plain.split(" — ")]
        if len(parts) >= 3 and parts[0] in {"Deadline", "Event"}:
            if _token_containment(parts[2], about_blob) >= 0.55 or _MONEY.search(parts[2]):
                plain = f"{parts[0]} — {parts[1]}"
        compact_facts.append(f"• {plain}")
    about_lines, action_lines, compact_facts = _deduplicate_sections(
        about_lines, action_lines, compact_facts, source_text=sanitized
    )
    lines: list[str] = []
    lines.extend(_field_block("About", "\n".join(about_lines) or "No usable body."))
    lines.extend(_field_block("Action", "\n".join(action_lines) if action_lines else "None"))
    lines.extend(_field_block("Facts", "\n".join(compact_facts) if compact_facts else "None"))
    return "\n".join(lines)


def _heuristic(
    sanitized: str, sender: str, subject: str, style: str = "bullet", sent_date: str = ""
) -> dict[str, Any]:
    del style
    text = f"{subject}\n{sanitized}"
    low = text.lower()
    urgency = 1
    if any(k in low for k in ("deadline", "viva", "due ", "action required", "invoice", "meeting", "statement")):
        urgency = 4
    elif any(k in low for k in ("newsletter", "unsubscribe", "fyi", "roundup", "otp", "verification code")):
        urgency = 1
    deadline = None
    for token in re.findall(r"\b(20\d{2}-\d{2}-\d{2})\b", text):
        if _date_kind(token, text) == "Deadline":
            deadline = token
            break
    asks = _asks(sanitized)
    items = [ln.strip() for ln in asks.splitlines() if ln.strip() and ln.strip().lower() != "none"]
    summary = _content_facts(sanitized, sender, subject, deadline, sent_date, asks)
    return {
        "summary": summary,
        "urgency_score": urgency,
        "deadline": deadline,
        "action_items": items[:12],
        "attachment_notes": {},
        "engine_backend": "heuristic",
        "summary_style": CONCISE_STYLE,
    }


def _briefing_field(summary: str, name: str) -> str:
    capture = False
    chunks: list[str] = []
    for raw in (summary or "").splitlines():
        match = _LABEL.match(raw.strip())
        if match:
            label = match.group(1).lower()
            if capture:
                break
            if label == name.lower():
                capture = True
                val = match.group(2).strip().strip("*").strip()
                if val:
                    chunks.append(val)
            continue
        if capture:
            chunks.append(raw.strip())
    return "\n".join(part for part in chunks if part)


_STOP_WORDS = {
    "the", "a", "an", "to", "is", "are", "was", "were", "be", "been", "being",
    "have", "has", "had", "will", "would", "can", "could", "should", "may", "might",
    "for", "of", "in", "on", "at", "by", "with", "from", "into", "this", "that",
    "these", "those", "your", "you", "our", "we", "it", "its", "if", "or", "and",
    "as", "mail", "email", "message", "notification", "reminder", "alert", "note",
    "update", "details", "information", "please", "kindly", "also", "then",
}

_EMPTY_VALUE_RE = re.compile(
    r"^(?:none(?:\s+(?:provided|specified|found|available|applicable))?|"
    r"not\s+(?:provided|specified|applicable|available|mentioned)|"
    r"n/?a|null|nil|unknown|\[\s*\]|\{\s*\}|-+|—+|no\s+(?:deadline|event|amount|reference|action(?:\s+(?:required|needed))?))\.?$",
    re.I,
)

_LABEL_SEP_RE = re.compile(r"^([A-Za-z][A-Za-z0-9 &/]{1,26}?)\s*(?:—|:|\s-\s)\s*(.+)$")
_SWAP_LABELS = {
    "due date", "deadline", "invoice amount", "amount", "date", "event",
    "time", "location", "venue", "phone", "phone number", "email", "email address",
    "reference", "order", "invoice",
}
_IMPERATIVE_START = re.compile(
    r"^(?:attend|confirm|pay|log\s*in|sign\s*in|check|review|follow|contact|call|"
    r"reply|submit|complete|verify|arrange|change|update|please|you\s+(?:need|should|must|can)|"
    r"you\s+are\s+advised)\b",
    re.I,
)
_REQUIRED_ACTION_VERB = re.compile(
    r"\b(?:pay|submit|confirm|attend|reply|respond|change|verify|reset|upload|"
    r"complete|complete|rsvp|register|book|renew|sign|approve|send|call|contact|"
    r"revoke|secure|arrange)\b",
    re.I,
)
_VAGUE_ACTION_START = re.compile(
    r"^(?:consider\b|read more\b|follow the (?:prompts|instructions)\b|"
    r"if you have any (?:doubts|questions)\b)",
    re.I,
)
_META_PREFIX_RE = re.compile(
    r"^(?:this email (?:is about|provides|informs you(?: about)?|contains|reminds you(?: to)?)|"
    r"you received this email(?:\s+to)?)\s+",
    re.I,
)
_REDACT_TOKEN_RE = re.compile(r"\[REDACTED_[A-Z0-9_]+\]")


def _stem_token(tok: str) -> str:
    if len(tok) > 4 and tok.endswith("ing"):
        return tok[:-3]
    if len(tok) > 3 and tok.endswith("ed"):
        return tok[:-2]
    if len(tok) > 3 and tok.endswith("s"):
        return tok[:-1]
    return tok


def _content_tokens(text: str) -> set[str]:
    clean = re.sub(r"[^a-z0-9]+", " ", (text or "").lower())
    out: set[str] = set()
    for raw in clean.split():
        if raw in _STOP_WORDS or (len(raw) < 2 and not raw.isdigit()):
            continue
        out.add(_stem_token(raw))
    return out


def _token_containment(cand: str, ref: str) -> float:
    ct = _content_tokens(cand)
    if not ct:
        return 1.0
    rt = _content_tokens(ref)
    if not rt:
        return 0.0
    return len(ct & rt) / len(ct)


def _strip_ungrounded_redactions(text: str, source_text: str) -> str:
    if not source_text or "[REDACTED_" not in text:
        return text
    out = text
    for tok in set(_REDACT_TOKEN_RE.findall(text)):
        if tok not in source_text:
            out = out.replace(tok, "").strip()
    out = re.sub(r"\s+", " ", out).strip(" -—:;,.")
    return out


def _is_junk_item(text: str) -> bool:
    clean = (text or "").strip(" •-\t")
    if not clean:
        return True
    if _EMPTY_VALUE_RE.match(clean):
        return True
    low = clean.lower()
    if low.startswith(("you received this email", "this email was sent", "sent —", "sent:")):
        return True
    if "when this mail was sent" in low:
        return True
    m = _LABEL_SEP_RE.match(clean)
    if m and _EMPTY_VALUE_RE.match(m.group(2).strip()):
        return True
    return False


def _format_fact_line(body: str) -> str:
    clean = body.strip(" •-\t")
    if " — " in clean:
        left, right = clean.split(" — ", 1)
        if right.strip().lower() in _SWAP_LABELS and left.strip():
            return f"{right.strip()} — {left.strip()}"
        return clean
    if " - " in clean:
        left, right = clean.split(" - ", 1)
        if right.strip().lower() in _SWAP_LABELS and left.strip():
            return f"{right.strip()} — {left.strip()}"
        if len(left.strip()) <= 26 and left.strip():
            return f"{left.strip()} — {right.strip()}"
    if not clean.lower().startswith(("http://", "https://")):
        m = re.match(r"^([A-Za-z][A-Za-z0-9 &/]{1,24})\s*:\s*(.+)$", clean)
        if m and not re.match(r"^\d{1,2}:\d{2}", clean):
            return f"{m.group(1).strip()} — {m.group(2).strip()}"
    return clean


def _deduplicate_sections(
    about_lines: list[str],
    action_lines: list[str],
    facts_lines: list[str],
    *,
    source_text: str = "",
) -> tuple[list[str], list[str], list[str]]:
    def scrub(items: list[str], *, as_facts: bool = False) -> list[str]:
        kept: list[str] = []
        for raw in items:
            has_bullet = raw.lstrip().startswith("• ")
            body = re.sub(r"^•\s+", "", raw).strip()
            body = _strip_ungrounded_redactions(body, source_text)
            if as_facts:
                body = _format_fact_line(body)
            if _is_junk_item(body):
                continue
            kept.append(f"• {body}" if (has_bullet or as_facts) else body)
        return kept

    about_clean = scrub(about_lines)
    action_clean = scrub(action_lines)
    facts_clean = scrub(facts_lines, as_facts=True)

    # 1. Deduplicate actions internally & prune vague actions duplicating About
    dedup_actions: list[str] = []
    about_blob = " ".join(re.sub(r"^•\s+", "", x) for x in about_clean)
    for item in action_clean:
        plain = re.sub(r"^•\s+", "", item).strip()
        if any(_token_containment(plain, re.sub(r"^•\s+", "", prev)) >= 0.72 for prev in dedup_actions):
            continue
        cont = _token_containment(plain, about_blob)
        if cont >= 0.85 and (
            _VAGUE_ACTION_START.match(plain) or not _REQUIRED_ACTION_VERB.search(plain)
        ):
            continue
        dedup_actions.append(f"• {plain}")

    # 2. Trim redundant imperative tail sentences from About when covered in Action
    action_blob = " ".join(re.sub(r"^•\s+", "", x) for x in dedup_actions)
    refined_about: list[str] = []
    for item in about_clean:
        if item.startswith("• "):
            plain = item[2:].strip()
            if action_blob and _token_containment(plain, action_blob) >= 0.75:
                continue
            refined_about.append(item)
            continue
        sents = _split_sentences(item) or [item]
        kept_sents: list[str] = []
        for sent in sents:
            cleaned_sent = _META_PREFIX_RE.sub("", sent).strip()
            if cleaned_sent and cleaned_sent[0].islower():
                cleaned_sent = cleaned_sent[0].upper() + cleaned_sent[1:]
            cand = cleaned_sent or sent
            if (
                action_blob
                and (len(kept_sents) >= 1 or len(sents) > 1)
                and _IMPERATIVE_START.match(cand)
                and _token_containment(cand, action_blob) >= 0.60
            ):
                continue
            kept_sents.append(cand)
        merged = " ".join(kept_sents).strip() or item
        refined_about.append(merged)
    about_final = refined_about or about_clean

    # 3. Drop Facts already stated in About or Action, and deduplicate within Facts
    final_about_blob = " ".join(re.sub(r"^•\s+", "", x) for x in about_final)
    dedup_facts: list[str] = []
    for item in facts_clean:
        plain = re.sub(r"^•\s+", "", item).strip()
        if plain.startswith("File — "):
            if any(re.sub(r"^•\s+", "", prev) == plain for prev in dedup_facts):
                continue
            dedup_facts.append(f"• {plain}")
            continue
        if " — " in plain:
            _lbl, val_part = plain.split(" — ", 1)
            if _is_junk_item(val_part):
                continue
            if _token_containment(val_part, final_about_blob) >= 0.70:
                continue
            if action_blob and _token_containment(val_part, action_blob) >= 0.80:
                continue
        else:
            if _token_containment(plain, f"{final_about_blob} {action_blob}") >= 0.55:
                continue
        if any(
            _token_containment(plain, re.sub(r"^•\s+", "", prev)) >= 0.72
            for prev in dedup_facts
        ):
            continue
        dedup_facts.append(f"• {plain}")

    return about_final, dedup_actions, dedup_facts


def _clean_section_lines(raw_text: str, *, allow_bullets: bool = True) -> list[str]:
    out: list[str] = []
    for ln in (raw_text or "").splitlines():
        line = ln.strip()
        if not line:
            continue
        line = re.sub(r"^\*{1,2}([^*]+)\*{1,2}$", r"\1", line).strip()
        is_bullet = bool(re.match(r"^(?:[-*•]|\d+\.)\s+", line))
        body = re.sub(r"^(?:[-*•]|\d+\.)\s+", "", line).strip()
        if not body or _is_filler(body) or _is_junk_item(body):
            continue
        body = re.sub(r"\d{4}-\d{2}-\d{2}T\S+", lambda m: format_sent_display(m.group(0)), body)
        if allow_bullets and is_bullet:
            out.append(f"• {body}")
        else:
            out.append(body)
    return out


def _normalize_summary_text(raw_summary: str, *, source_text: str = "") -> str:
    text = (raw_summary or "").strip()
    if not text:
        return ""
    about_lines: list[str] = []
    action_lines: list[str] = []
    facts_lines: list[str] = []
    unlabeled: list[str] = []
    bucket = "unlabeled"

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        clean_hdr = re.sub(r"^(?:#{1,4}\s*|\*{1,2})", "", line)
        clean_hdr = re.sub(r"\*{1,2}(?=:)", "", clean_hdr)
        m = re.match(r"^(About|Action|Facts|Asks|Dates|Summary|Why it matters)\s*:\s*(.*)$", clean_hdr, re.I)
        if m:
            key = m.group(1).lower()
            rest = re.sub(r"^\*{1,2}", "", m.group(2)).strip()
            if key in {"about", "summary", "why it matters"}:
                bucket = "about"
                if rest:
                    about_lines.append(rest)
            elif key in {"action", "asks"}:
                bucket = "action"
                if rest:
                    action_lines.append(rest)
            elif key in {"facts", "dates"}:
                bucket = "facts"
                if rest:
                    facts_lines.append(rest)
            continue
        if bucket == "about":
            about_lines.append(line)
        elif bucket == "action":
            action_lines.append(line)
        elif bucket == "facts":
            facts_lines.append(line)
        else:
            unlabeled.append(line)

    if not about_lines and unlabeled:
        about_lines = unlabeled

    about_clean = _clean_section_lines("\n".join(about_lines))
    action_clean = _clean_section_lines("\n".join(action_lines))
    facts_clean = _clean_section_lines("\n".join(facts_lines))

    if not about_clean:
        return ""
    about_clean, action_clean, facts_clean = _deduplicate_sections(
        about_clean, action_clean, facts_clean, source_text=source_text
    )
    if not about_clean:
        return ""

    lines: list[str] = []
    lines.extend(_field_block("About", "\n".join(about_clean)))
    lines.extend(_field_block("Action", "\n".join(action_clean) if action_clean else "None"))
    lines.extend(_field_block("Facts", "\n".join(facts_clean) if facts_clean else "None"))
    return "\n".join(lines)


def is_concise_summary(summary: str) -> bool:
    text = (summary or "").strip()
    if not text or len(text) > 4500:
        return False
    if any(ch in text for ch in "\u200b\u200c\u200d"):
        return False
    if re.search(r"(?im)^(ask|money|who|why it matters|asks|reply to|sender|subject):", text):
        return False
    if re.search(r"(?im)^(?:•\s*)?amount\s+—\s+rs\.?,?\s*$", text):
        return False
    low = text.lower()
    for need in ("about:", "action:", "facts:"):
        if need not in low:
            return False
    about = _briefing_field(text, "About")
    if len(about.split()) < 3:
        return False
    if "…" in about or about.endswith("..."):
        return False
    if about.endswith(",") or about.endswith(";") or about.endswith(":"):
        return False
    low_about = about.lower()
    if any(
        s in low_about
        for s in ("look funky", "view it in browser", "<meta", "<!doctype", "system-generated")
    ):
        return False
    action = _briefing_field(text, "Action")
    if action.startswith(".") or "system-generated" in action.lower():
        return False
    if re.search(r"(?im)^(?:•\s*)?(?:\[\]|null)\s*$", action):
        return False
    facts = _briefing_field(text, "Facts")
    if re.search(r"(?i)amount\s+—\s*(?:₹|rs\.?)\s*\d{1,2}(?:\s|$)", facts):
        return False
    if re.search(r"\d{4}-\d{2}-\d{2}T", facts):
        return False
    if re.search(r"(?i)\bwhen this mail was sent\b", facts):
        return False
    if re.search(r"(?im)^(?:•\s*)?(?:deadline|event|amount|reference)\s*:\s*(?:null|none(?:\s+(?:provided|specified))?)\.?\s*$", facts):
        return False
    return True


def repair_json(payload: str) -> dict[str, Any] | None:
    if not payload:
        return None
    text = payload.strip()
    if "```" in text:
        text = re.sub(r"^```(?:json)?", "", text.strip(), flags=re.I).strip()
        text = text.replace("```", "").strip()
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            return data
    except json.JSONDecodeError:
        pass
    try:
        data = json_repair.repair_json(text, return_objects=True)
        if isinstance(data, dict):
            return data
        if isinstance(data, str):
            data = json.loads(data)
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    match = re.search(r"\{.*\}", text, re.S)
    if match:
        try:
            data = json_repair.repair_json(match.group(0), return_objects=True)
            if isinstance(data, dict):
                return data
        except Exception:
            return None
    return None


def _deadline_grounded(iso_date: str, source_text: str) -> bool:
    if not iso_date:
        return False
    if iso_date in source_text:
        return True
    try:
        dt = datetime.strptime(iso_date, "%Y-%m-%d")
    except ValueError:
        return False
    day = str(dt.day)
    day0 = f"{dt.day:02d}"
    mon_short = dt.strftime("%b").lower()
    mon_full = dt.strftime("%B").lower()
    year = str(dt.year)
    low = source_text.lower()
    return any(
        pat in low
        for pat in (
            f"{day} {mon_short} {year}",
            f"{day0} {mon_short} {year}",
            f"{day} {mon_full} {year}",
            f"{day0} {mon_full} {year}",
            f"{mon_short} {day}, {year}",
            f"{mon_short} {day} {year}",
            f"{mon_full} {day}, {year}",
            f"{mon_full} {day} {year}",
            f"{day0}/{dt.month:02d}/{year}",
            f"{day0}-{dt.month:02d}-{year}",
        )
    )


def _format_list_field(items: Any, *, bullet_always: bool = True) -> list[str]:
    if isinstance(items, str):
        raw_lines = [ln.strip() for ln in items.splitlines() if ln.strip()]
    elif isinstance(items, list):
        raw_lines = [str(x).strip() for x in items if str(x).strip()]
    else:
        return []
    cleaned: list[str] = []
    for raw in raw_lines:
        body = re.sub(r"^(?:[-*•]|\d+\.)\s+", "", raw).strip()
        if not body or _is_filler(body) or _is_junk_item(body):
            continue
        body = re.sub(r"\d{4}-\d{2}-\d{2}T\S+", lambda m: format_sent_display(m.group(0)), body)
        body = re.sub(r"\b(20\d{2}-\d{2}-\d{2})\b", lambda m: _human_date_token(m.group(1)), body)
        if body not in cleaned:
            cleaned.append(f"• {body}" if bullet_always else body)
    return cleaned


def _assemble_structured_summary(data: dict[str, Any], *, source_text: str = "") -> str:
    raw_about = data.get("about")
    if isinstance(raw_about, list):
        about_lines = _clean_section_lines("\n".join(str(x) for x in raw_about))
    else:
        about_lines = _clean_section_lines(str(raw_about or ""))
    if not about_lines:
        return ""
    actions = _format_list_field(data.get("actions") or data.get("action_items"))
    facts = _format_list_field(data.get("facts"))
    about_lines, actions, facts = _deduplicate_sections(
        about_lines, actions, facts, source_text=source_text
    )
    if not about_lines:
        return ""
    lines: list[str] = []
    lines.extend(_field_block("About", "\n".join(about_lines)))
    lines.extend(_field_block("Action", "\n".join(actions) if actions else "None"))
    lines.extend(_field_block("Facts", "\n".join(facts) if facts else "None"))
    return "\n".join(lines)


def _normalize(
    data: dict[str, Any],
    fallback: dict[str, Any],
    backend: str,
    source_text: str,
) -> dict[str, Any]:
    urgency = data.get("urgency_score", fallback["urgency_score"])
    try:
        urgency = int(urgency)
    except (TypeError, ValueError):
        urgency = fallback["urgency_score"]
    urgency = max(1, min(5, urgency))
    low = source_text.lower()
    if any(k in low for k in ("deadline", "viva", "invoice", "action required")):
        urgency = max(urgency, 4)

    deadline = data.get("deadline")
    if deadline in ("None", "none", "null", "", None):
        deadline = None
    elif isinstance(deadline, str):
        m = re.search(r"(20\d{2}-\d{2}-\d{2})", deadline)
        deadline = m.group(1) if m else None
        if deadline and not _deadline_grounded(deadline, source_text):
            deadline = None

    items = data.get("actions") or data.get("action_items") or fallback["action_items"]
    if isinstance(items, str):
        items = [items]
    if not isinstance(items, list):
        items = fallback["action_items"]
    items = [
        _strip_ungrounded_redactions(str(x).strip(" •-\t"), source_text)
        for x in items
        if str(x).strip() and not _is_junk_item(str(x).strip(" •-\t"))
    ]
    items = [x for x in items if x]

    summary = ""
    if data.get("about"):
        candidate = _assemble_structured_summary(data, source_text=source_text)
        if candidate and is_concise_summary(candidate):
            summary = candidate

    if not summary:
        raw_summary = str(data.get("summary") or "").strip()
        normalized_summary = _normalize_summary_text(raw_summary, source_text=source_text)
        if normalized_summary and is_concise_summary(normalized_summary):
            summary = normalized_summary
        elif is_concise_summary(raw_summary):
            summary = raw_summary
        else:
            summary = fallback["summary"]
            backend = fallback["engine_backend"]

    if summary:
        kept_actions = [
            re.sub(r"^•\s+", "", ln).strip()
            for ln in _briefing_field(summary, "Action").splitlines()
            if ln.strip() and ln.strip().lower() != "none"
        ]
        if kept_actions or _briefing_field(summary, "Action").strip().lower() == "none":
            items = kept_actions

    raw_att_notes = data.get("attachment_notes")
    att_notes: dict[str, str] = {}
    if isinstance(raw_att_notes, dict):
        for k, v in raw_att_notes.items():
            name = str(k or "").strip()
            note = clean_mail_text(str(v or ""))
            if name and note:
                att_notes[name] = note

    return {
        "summary": summary,
        "urgency_score": urgency,
        "deadline": deadline,
        "action_items": items[:12],
        "attachment_notes": att_notes,
        "engine_backend": backend,
        "summary_style": CONCISE_STYLE,
    }


def _ollama_chat(
    messages: list[dict[str, Any]],
    *,
    models: list[str],
    num_ctx: int = 8192,
    json_mode: bool = True,
    timeout: int = 120,
) -> tuple[str | None, str]:
    if not models:
        return None, ""
    try:
        import requests
    except ImportError:
        return None, ""

    for model in models:
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": False,
            "options": {"temperature": 0.1, "num_ctx": num_ctx},
        }
        if json_mode:
            payload["format"] = "json"
        try:
            resp = requests.post(
                f"http://{OLLAMA_HOST}:{OLLAMA_PORT}/api/chat",
                json=payload,
                timeout=timeout,
            )
            if resp.status_code in {401, 402, 404}:
                _FAILED_MODELS.add(model)
                continue
            if resp.status_code != 200:
                continue
            body = resp.json()
            content = (
                body.get("message", {}).get("content")
                or body.get("response")
                or ""
            )
            if content and content.strip():
                return content.strip(), model
        except Exception:
            continue
    return None, ""


def _ollama_complete(
    prompt: str, *, json_mode: bool = True, fast: bool = False
) -> tuple[str | None, str]:
    text_models, _vision_models = _discover_ollama_models()
    if not text_models:
        return None, ""
    models = list(text_models)
    if fast and len(models) > 1:
        # Prefer a fast 2B-4B model for map-stage chunk distillation when available
        small = [m for m in models if any(tag in m.lower() for tag in (":2b", ":3b", ":4b"))]
        if small:
            models = small + [m for m in models if m not in small]
    num_ctx = min(16384, max(4096, (len(prompt) // 3) + 1536))
    sys_msg = (
        "You write crisp, high-signal email briefings as valid JSON only using keys: "
        "about, actions, facts, urgency_score, deadline, attachment_notes. "
        "Capture all essential points from the full email and attachments without fluff or useless text."
        if json_mode
        else "Extract only relevant, concrete points, actions, dates, amounts, and file findings concisely. No filler."
    )
    return _ollama_chat(
        [
            {"role": "system", "content": sys_msg},
            {"role": "user", "content": prompt},
        ],
        models=models,
        num_ctx=num_ctx,
        json_mode=json_mode,
        timeout=120,
    )


def describe_image(data: bytes, *, filename: str = "", ocr_hint: str = "") -> str:
    """Use a local multimodal vision model (via Ollama) to read an image attachment."""
    if not data:
        return ""
    _text_models, vision_models = _discover_ollama_models()
    if not vision_models:
        return ""
    try:
        from PIL import Image

        im = Image.open(io.BytesIO(data))
        if im.mode not in ("RGB", "L"):
            im = im.convert("RGB")
        max_side = max(im.width, im.height)
        if max_side > 1600:
            scale = 1600.0 / max_side
            im = im.resize((max(1, int(im.width * scale)), max(1, int(im.height * scale))))
        buf = io.BytesIO()
        im.save(buf, format="PNG" if max_side <= 1200 else "JPEG", quality=88)
        encoded = base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:
        encoded = base64.b64encode(data).decode("ascii")

    hint_block = f"\nOCR text already detected (verify and expand with visual details):\n{ocr_hint[:2500]}" if ocr_hint.strip() else ""
    prompt = (
        f"Inspect this email image ({filename or 'image'}).\n"
        "If it is purely a decorative logo, divider, social button, or spacer with no useful content, "
        "reply with exactly: DECORATIVE\n"
        "Otherwise extract ALL meaningful information clearly and concisely:\n"
        "- Transcribe key text, numbers, amounts, dates, deadlines, IDs, emails, and table values.\n"
        "- Briefly describe what any chart, diagram, receipt, form, or screenshot shows.\n"
        "Do not invent text that is not visible. No fluff."
        f"{hint_block}"
    )
    content, _used = _ollama_chat(
        [{"role": "user", "content": prompt, "images": [encoded]}],
        models=vision_models,
        num_ctx=8192,
        json_mode=False,
        timeout=90,
    )
    return (content or "").strip()


_llm = None
_llm_failed = False


def llama_status() -> dict[str, str]:
    from modules.provision import gguf_path, read_status

    text_models, vision_models = _discover_ollama_models()
    if text_models or vision_models:
        parts = []
        if text_models:
            parts.append(text_models[0])
        if vision_models and (not text_models or vision_models[0] != text_models[0]):
            parts.append(f"vision: {vision_models[0]}")
        return {
            "state": "ready",
            "label": f"Local Ollama ({', '.join(parts)})",
            "detail": "Running locally via Ollama at 127.0.0.1:11434.",
        }

    status = read_status()
    path = gguf_path()
    if _llm is not None:
        return {
            "state": "ready",
            "label": "Qwen 2.5 3B @ 127.0.0.1 (llama.cpp)",
            "detail": status.get("detail") or "In-process llama-cpp-python is loaded.",
        }
    if path and not _llm_failed:
        return {
            "state": "loading",
            "label": "Qwen 2.5 3B GGUF on disk — ready",
            "detail": str(path),
        }
    if status.get("state") == "error" or _llm_failed:
        return {
            "state": "fallback",
            "label": "Heuristic extractor (local LLM unavailable)",
            "detail": status.get("detail") or "",
        }
    return {
        "state": "provisioning",
        "label": "Provisioning local GGUF…",
        "detail": status.get("detail") or "First-run download into app storage.",
    }


def _load_llama():
    global _llm, _llm_failed
    if _llm is not None:
        return _llm
    if _llm_failed:
        return None
    try:
        from llama_cpp import Llama
    except ImportError:
        _llm_failed = True
        return None

    from modules.provision import gguf_path

    path = gguf_path()
    if not path:
        return None
    try:
        _llm = Llama(
            model_path=str(path),
            n_ctx=8192,
            n_threads=4,
            n_gpu_layers=0,
            chat_format="qwen",
            verbose=False,
        )
        return _llm
    except Exception:
        try:
            _llm = Llama(
                model_path=str(path),
                n_ctx=4096,
                n_threads=4,
                n_gpu_layers=0,
                verbose=False,
            )
            return _llm
        except Exception:
            _llm_failed = True
            return None


def _llama_complete(prompt: str) -> str | None:
    llm = _load_llama()
    if llm is None:
        return None
    clipped = prompt[:11000]
    try:
        result = llm.create_chat_completion(
            messages=[
                {
                    "role": "system",
                    "content": "You write crisp About/Action/Facts email briefings as JSON only. Finish every sentence.",
                },
                {"role": "user", "content": clipped},
            ],
            temperature=0.1,
            max_tokens=1200,
        )
        return result["choices"][0]["message"]["content"]
    except Exception:
        return None


def _split_chunks(text: str, chunk_size: int = _CHUNK_CHARS) -> list[str]:
    if len(text) <= chunk_size:
        return [text]
    chunks: list[str] = []
    cur: list[str] = []
    cur_len = 0
    for block in text.split("\n\n"):
        block = block.strip()
        if not block:
            continue
        if len(block) > chunk_size:
            if cur:
                chunks.append("\n\n".join(cur))
                cur = []
                cur_len = 0
            for start in range(0, len(block), chunk_size):
                chunks.append(block[start : start + chunk_size])
            continue
        if cur_len + len(block) + 2 > chunk_size and cur:
            chunks.append("\n\n".join(cur))
            cur = [block]
            cur_len = len(block)
        else:
            cur.append(block)
            cur_len += len(block) + 2
    if cur:
        chunks.append("\n\n".join(cur))
    return chunks[:_MAX_CHUNKS]


def _condense_long_content(
    cleaned: str, *, sender: str, subject: str
) -> tuple[str, str]:
    """Read every chunk of a long email/attachment via AI before final synthesis."""
    chunks = _split_chunks(cleaned, _CHUNK_CHARS)
    if len(chunks) <= 1:
        return cleaned, ""
    notes: list[str] = []
    used_model = ""
    total = len(chunks)
    for idx, chunk in enumerate(chunks, start=1):
        prompt = (
            f"Part {idx} of {total} from email.\n"
            f"From: {sender}\nSubject: {subject}\n\n"
            "Extract ONLY the relevant, essential points, user action requests, "
            "deadlines/dates, amounts, IDs, and attachment facts from this part in crisp bullets. "
            "Drop all marketing fluff, greetings, tracking links, and boilerplate.\n\n"
            f"CONTENT:\n{chunk}"
        )
        res, model = _ollama_complete(prompt, json_mode=False, fast=True)
        if res is None:
            res = _llama_complete(prompt)
        if model and not used_model:
            used_model = model
        if res and res.strip():
            notes.append(f"[Part {idx}/{total} Summary]\n{res.strip()}")
        else:
            notes.append(f"[Part {idx}/{total} Excerpt]\n{chunk[:1800]}")
    return "\n\n".join(notes), used_model


def summarize_attachment(filename: str, content: str, *, ctype: str = "") -> str:
    """Produce a concise AI summary of a single attachment's full content."""
    cleaned = clean_for_ai(content)
    if not cleaned:
        return ""
    if len(cleaned) <= 220 and not _discover_ollama_models()[0]:
        return cleaned
    digest_text, _ = _condense_long_content(cleaned, sender="", subject=filename)
    prompt = (
        f"Summarize this email attachment concisely in 1 to 3 crisp sentences or short bullet points.\n"
        f"Filename: {filename}\nType: {ctype or 'document'}\n"
        "Include ONLY key takeaways, figures, dates, amounts, or action items. "
        "Do not copy raw header/footer boilerplate or filler.\n\n"
        f"FILE CONTENT:\n{digest_text[:14000]}"
    )
    res, _model = _ollama_complete(prompt, json_mode=False, fast=True)
    if res is None:
        res = _llama_complete(prompt)
    if res and res.strip():
        return clean_mail_text(res.strip())[:900]
    return ""


def ai_ready() -> bool:
    text_models, _ = _discover_ollama_models()
    return bool(text_models or _load_llama() is not None)


def extract_email(
    sanitized_body: str,
    *,
    sender: str,
    subject: str,
    style: str = "bullet",
    use_slm: bool = True,
    sent_date: str = "",
) -> dict[str, Any]:
    cleaned_raw = clean_mail_text(sanitized_body)
    sanitized, _, _ = redact(cleaned_raw)
    ai_input = clean_for_ai(sanitized)
    fallback = _heuristic(ai_input or sanitized, sender, subject, style, sent_date)
    grounded = f"{subject}\n{sanitized}"
    if not use_slm:
        fallback["engine_backend"] = "heuristic"
        return fallback

    working_input = ai_input or sanitized
    if len(working_input) > _SINGLE_PASS_CHARS:
        working_input, _ = _condense_long_content(
            working_input, sender=sender, subject=subject
        )

    prompt = _build_prompt(working_input, sender, subject, sent_date)
    raw = None
    backend = "heuristic"
    text_models, _ = _discover_ollama_models()
    if text_models:
        raw, model_used = _ollama_complete(prompt, json_mode=True)
        if raw:
            backend = f"ollama:{model_used}"
    if raw is None:
        raw = _llama_complete(prompt)
        if raw:
            backend = "llama.cpp"

    parsed = repair_json(raw or "")
    if not parsed:
        # Retry once if raw text looks like prose summary rather than JSON
        if raw and len(raw.strip().split()) >= 8:
            normalized = _normalize_summary_text(raw, source_text=grounded)
            if normalized and is_concise_summary(normalized):
                return {
                    **fallback,
                    "summary": normalized,
                    "engine_backend": backend,
                    "summary_style": CONCISE_STYLE,
                }
        fallback["engine_backend"] = "heuristic"
        if fallback.get("deadline") and fallback["deadline"] not in grounded:
            fallback["deadline"] = None
        return fallback
    return _normalize(parsed, fallback, backend, grounded)
