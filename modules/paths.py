from __future__ import annotations

import os
import sys
from pathlib import Path


def frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def resource_root() -> Path:
    """Read-only files shipped with the app (ui/dist, fixtures)."""
    if frozen():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass)
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def writable_root() -> Path:
    """SQLite, vault, models — always on this PC, never a public host."""
    if frozen():
        base = os.environ.get("LOCALAPPDATA")
        if base:
            return Path(base) / "Focalize"
        return Path.home() / "AppData" / "Local" / "Focalize"
    return resource_root()


ROOT = resource_root()
STORAGE = writable_root() / "storage" if frozen() else ROOT / "storage"
FIXTURES = ROOT / "fixtures" / "demo_inbox"
MODELS_DIR = STORAGE / "models"
GGUF_DIR = MODELS_DIR / "gguf"
DB_PATH = STORAGE / "focalize_master.db"
VAULT_KEY_PATH = STORAGE / ".vault_key"
VAULT_FILE_PATH = STORAGE / "credentials.vault"
PROVISION_STATUS_PATH = STORAGE / "provision_status.json"
ATTACH_DIR = STORAGE / "attachments"

PRIMARY_GGUF_NAME = "qwen2.5-3b-instruct-q4_k_m.gguf"
PRIMARY_GGUF_REPO = "Qwen/Qwen2.5-3B-Instruct-GGUF"
FALLBACK_GGUF_NAME = "Llama-3.2-3B-Instruct-Q4_K_M.gguf"
FALLBACK_GGUF_REPO = "bartowski/Llama-3.2-3B-Instruct-GGUF"


def ensure_storage() -> None:
    STORAGE.mkdir(parents=True, exist_ok=True)
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    GGUF_DIR.mkdir(parents=True, exist_ok=True)
    ATTACH_DIR.mkdir(parents=True, exist_ok=True)
