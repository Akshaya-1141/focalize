from __future__ import annotations

from pathlib import Path

from modules.fetcher import ParsedMail, parse_eml_bytes
from modules.paths import FIXTURES


def load_demo_inbox(directory: Path | None = None) -> list[ParsedMail]:
    root = directory or FIXTURES
    if not root.exists():
        return []
    mails: list[ParsedMail] = []
    for path in sorted(root.glob("*.eml")):
        mails.append(parse_eml_bytes(path.read_bytes()))
    return mails
