from __future__ import annotations

import json
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from modules.paths import VAULT_FILE_PATH, VAULT_KEY_PATH, ensure_storage

SERVICE = "focalize-mailbox"
PDF_SERVICE = "focalize-pdf"


def _fernet() -> Fernet:
    ensure_storage()
    if not VAULT_KEY_PATH.exists():
        VAULT_KEY_PATH.write_bytes(Fernet.generate_key())
        try:
            VAULT_KEY_PATH.chmod(0o600)
        except OSError:
            pass
    return Fernet(VAULT_KEY_PATH.read_bytes())


def _read_vault() -> dict[str, Any]:
    if not VAULT_FILE_PATH.exists():
        return {}
    try:
        payload = _fernet().decrypt(VAULT_FILE_PATH.read_bytes())
        data = json.loads(payload.decode("utf-8"))
        return data if isinstance(data, dict) else {}
    except (InvalidToken, json.JSONDecodeError, OSError):
        return {}


def _write_vault(data: dict[str, Any]) -> None:
    ensure_storage()
    token = _fernet().encrypt(json.dumps(data).encode("utf-8"))
    VAULT_FILE_PATH.write_bytes(token)
    try:
        VAULT_FILE_PATH.chmod(0o600)
    except OSError:
        pass


def save_secret(account: str, secret: str) -> str:
    """Store mailbox secret. Returns backend used: keyring or encrypted-file."""
    account = account.strip()
    try:
        import keyring

        keyring.set_password(SERVICE, account, secret)
        return "keyring"
    except Exception:
        vault = _read_vault()
        vault[account] = secret
        _write_vault(vault)
        return "encrypted-file"


def load_secret(account: str) -> tuple[str | None, str]:
    account = (account or "").strip()
    if not account:
        return None, "none"
    try:
        import keyring

        value = keyring.get_password(SERVICE, account)
        if value:
            return value, "keyring"
    except Exception:
        pass
    vault = _read_vault()
    if account in vault:
        return str(vault[account]), "encrypted-file"
    return None, "none"


def save_pdf_password(digest: str, password: str) -> str:
    """Remember a PDF password on this PC. Never writes to git."""
    digest = (digest or "").strip()
    if not digest or not password:
        return "none"
    try:
        import keyring

        keyring.set_password(PDF_SERVICE, digest, password)
        return "keyring"
    except Exception:
        vault = _read_vault()
        vault[f"pdf:{digest}"] = password
        _write_vault(vault)
        return "encrypted-file"


def load_pdf_password(digest: str) -> str | None:
    digest = (digest or "").strip()
    if not digest:
        return None
    try:
        import keyring

        value = keyring.get_password(PDF_SERVICE, digest)
        if value:
            return value
    except Exception:
        pass
    vault = _read_vault()
    stored = vault.get(f"pdf:{digest}")
    return str(stored) if stored else None


def delete_secret(account: str) -> None:
    account = (account or "").strip()
    try:
        import keyring

        keyring.delete_password(SERVICE, account)
    except Exception:
        pass
    vault = _read_vault()
    if account in vault:
        vault.pop(account)
        _write_vault(vault)
