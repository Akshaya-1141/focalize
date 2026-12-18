from __future__ import annotations

import re

PROMO_HINT = re.compile(
    r"unsubscribe|newsletter|promotional|% off|discount|view jobs|"
    r"job alert|jobs for you|recommended for you|work from home jobs|"
    r"you have \d+\s+new message|sale\b|offer expires|"
    r"click here to (?:view|apply)|limited time|flash sale|"
    r"marketing@|promo@|deals@",
    re.I,
)
SOCIAL_HINT = re.compile(
    r"linkedin|facebook|instagram|twitter|x\.com|tiktok|"
    r"commented on your|liked your|started following|"
    r"notifications@facebook|notify@linkedin|mentions you",
    re.I,
)
SPAM_HINT = re.compile(
    r"you have won|nigerian|crypto airdrop|increase your follower|"
    r"work from home \$|click to claim|congratulations.{0,40}winner",
    re.I,
)
OTP_HINT = re.compile(
    r"\botp\b|verification code|one-?time (?:pass)?code|2fa|two-?factor|"
    r"security code is\s*\d|your code is\s*\d",
    re.I,
)
SECURITY_HINT = re.compile(
    r"security alert|new sign-?in|unusual (?:activity|sign)|"
    r"password (?:reset|changed|expir)|account lock|recovery email|"
    r"we blocked a sign-in|suspicious (?:sign|login)",
    re.I,
)
PROVIDER_SENDER = re.compile(
    r"no-?reply@(?:accounts\.)?google\.|@google\.com|@googlemail\.com|"
    r"@accountprotection\.microsoft\.|@microsoft\.com|@live\.com|"
    r"@account\.microsoft|@yahoo-inc\.com|@yahoo\.com|@yahoo-inc",
    re.I,
)
NEWSLETTER_HINT = re.compile(
    r"newsletter|weekly roundup|digest\b|view in browser|manage preferences",
    re.I,
)
RECEIPT_HINT = re.compile(
    r"\border confirmation\b|\breceipt\b|\bpayment received\b|"
    r"thanks for (?:your )?order|your order (?:is|#)|invoice paid",
    re.I,
)
NOREPLY_HINT = re.compile(
    r"no-?reply@|noreply@|donotreply|do-not-reply|mailer-daemon|notifications?@",
    re.I,
)
DEADLINE_HINT = re.compile(
    r"deadline|due on|due by|submit by|expires on|last date|"
    r"before \d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)",
    re.I,
)
REPLY_HINT = re.compile(
    r"please reply|kindly reply|waiting (?:for )?your (?:reply|response)|"
    r"can you (?:please )?(?:confirm|send|review)|rsvp|"
    r"let me know|need you to|could you|action required",
    re.I,
)
PAYMENT_HINT = re.compile(
    r"invoice|payment due|pay now|amount due|outstanding|"
    r"please pay|overdue|billing statement|bank statement|"
    r"e-?statement|account statement|closing balance",
    re.I,
)
MEETING_HINT = re.compile(
    r"\bmeeting\b|\binterview\b|\bviva\b|\bcalendar invite\b|"
    r"zoom link|google meet|teams meeting|scheduled for",
    re.I,
)
PERSONAL_HINT = re.compile(
    r"could you help|need a favour|need a favor|personal request|"
    r"when are you free|are you available",
    re.I,
)
ACTION_RECEIPT = re.compile(
    r"pay now|payment due|action required|dispute|refund request",
    re.I,
)


def classify(
    *,
    sender: str,
    subject: str,
    body: str,
    urgency: int = 1,
    pinned: bool = False,
) -> tuple[str, int, str]:
    """Return (category, urgency, priority_reason).

    Priority is only mail a person must handle. Unsure mail stays in All mail.
    """
    head = f"{sender}\n{subject}"
    body_text = body or ""
    blob = f"{sender}\n{subject}\n{body_text}"
    score = max(1, min(5, int(urgency or 1)))

    # Avoid misclassifying long newsletters/articles that happen to mention "OTP"
    if OTP_HINT.search(head) or (len(body_text) < 2500 and OTP_HINT.search(body_text)):
        return "otp", 1, ""
    if SECURITY_HINT.search(blob) and (
        PROVIDER_SENDER.search(sender) or SECURITY_HINT.search(head)
    ):
        return "security", 1, ""
    if SPAM_HINT.search(blob):
        return "spam", 1, ""
    if SOCIAL_HINT.search(head) or SOCIAL_HINT.search(sender):
        return "social", 1, ""
    if NEWSLETTER_HINT.search(blob) or (
        PROMO_HINT.search(blob) and NOREPLY_HINT.search(sender)
    ):
        if not (DEADLINE_HINT.search(head) or PAYMENT_HINT.search(head) or REPLY_HINT.search(head)):
            return "promo", min(score, 2), ""
    if PROMO_HINT.search(blob) and not (
        DEADLINE_HINT.search(head) or PAYMENT_HINT.search(head) or MEETING_HINT.search(head)
    ):
        return "promo", min(score, 2), ""
    if RECEIPT_HINT.search(blob) and not ACTION_RECEIPT.search(blob):
        return "receipt", 1, ""
    if NOREPLY_HINT.search(sender) and not (
        DEADLINE_HINT.search(blob)
        or PAYMENT_HINT.search(blob)
        or MEETING_HINT.search(blob)
        or REPLY_HINT.search(head)
    ):
        return "promo", 1, ""

    if pinned:
        return "critical", 5, "Pinned by your rule"

    reasons: list[str] = []
    if DEADLINE_HINT.search(blob):
        reasons.append("Deadline that needs a response")
        score = max(score, 4)
    if PAYMENT_HINT.search(blob):
        reasons.append("Payment or invoice to handle")
        score = max(score, 4)
    if MEETING_HINT.search(blob):
        reasons.append("Meeting or interview")
        score = max(score, 4)
    if REPLY_HINT.search(blob):
        reasons.append("Asks for a reply")
        score = max(score, 4)
    if PERSONAL_HINT.search(blob):
        reasons.append("Personal request")
        score = max(score, 4)

    if not reasons:
        return "normal", max(1, min(3, score)), ""
    reason = reasons[0] if len(reasons) == 1 else "; ".join(reasons[:3])
    if score >= 5:
        return "critical", 5, reason
    return "important", 4, reason


def is_priority_category(category: str) -> bool:
    return (category or "").lower() in {"important", "critical"}
