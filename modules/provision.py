from __future__ import annotations

import json
import threading
from pathlib import Path

from modules.paths import (
    FALLBACK_GGUF_NAME,
    FALLBACK_GGUF_REPO,
    GGUF_DIR,
    PRIMARY_GGUF_NAME,
    PRIMARY_GGUF_REPO,
    PROVISION_STATUS_PATH,
    ensure_storage,
)

_lock = threading.Lock()
_thread: threading.Thread | None = None


def _write_status(**kwargs) -> dict:
    ensure_storage()
    current = read_status()
    current.update(kwargs)
    PROVISION_STATUS_PATH.write_text(json.dumps(current, indent=2), encoding="utf-8")
    return current


def read_status() -> dict:
    if not PROVISION_STATUS_PATH.exists():
        return {
            "state": "idle",
            "detail": "Local engine has not started provisioning yet.",
            "gguf_path": None,
        }
    try:
        return json.loads(PROVISION_STATUS_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {"state": "idle", "detail": "Status file unreadable."}


def gguf_path() -> Path | None:
    primary = GGUF_DIR / PRIMARY_GGUF_NAME
    if primary.exists() and primary.stat().st_size > 100_000_000:
        return primary
    fallback = GGUF_DIR / FALLBACK_GGUF_NAME
    if fallback.exists() and fallback.stat().st_size > 100_000_000:
        return fallback
    matches = sorted(GGUF_DIR.glob("*.gguf"))
    for path in matches:
        if path.stat().st_size > 100_000_000:
            return path
    return None


def provision_sync() -> dict:
    from huggingface_hub import hf_hub_download

    ensure_storage()
    _write_status(state="provisioning", detail="Downloading Qwen2.5-3B Instruct Q4_K_M GGUF…")
    try:
        path = Path(
            hf_hub_download(
                repo_id=PRIMARY_GGUF_REPO,
                filename=PRIMARY_GGUF_NAME,
                local_dir=str(GGUF_DIR),
            )
        )
        return _write_status(
            state="ready",
            detail="Local Qwen2.5-3B GGUF is on disk.",
            gguf_path=str(gguf_path() or path),
        )
    except Exception as exc:
        try:
            _write_status(
                state="provisioning",
                detail=f"Qwen download failed ({exc}). Trying Llama 3.2 3B GGUF…",
            )
            path = Path(
                hf_hub_download(
                    repo_id=FALLBACK_GGUF_REPO,
                    filename=FALLBACK_GGUF_NAME,
                    local_dir=str(GGUF_DIR),
                )
            )
            return _write_status(
                state="ready",
                detail="Fallback Llama 3.2 3B GGUF is on disk.",
                gguf_path=str(path),
            )
        except Exception as exc2:
            return _write_status(
                state="error",
                detail=f"Could not provision local weights: {exc2}",
            )


def _ollama_model_ready() -> str | None:
    try:
        from modules.ai_engine import _discover_ollama_models, ollama_available

        if not ollama_available(timeout=0.3):
            return None
        text_models, _vision = _discover_ollama_models()
        return text_models[0] if text_models else None
    except Exception:
        return None


def ensure_model_setup(*, force_gguf: bool = False) -> dict:
    """Verify or download local AI weights synchronously (used by installer --setup)."""
    if not force_gguf:
        ollama_model = _ollama_model_ready()
        if ollama_model:
            return _write_status(
                state="ready",
                detail=f"Local Ollama model '{ollama_model}' detected on 127.0.0.1:11434.",
                gguf_path=str(gguf_path() or ""),
            )
    existing = gguf_path()
    if existing:
        return _write_status(
            state="ready",
            detail="Local GGUF weights already on disk.",
            gguf_path=str(existing),
        )
    return provision_sync()


def start_provision_background() -> None:
    global _thread
    from modules.paths import frozen

    with _lock:
        if _ollama_model_ready():
            _write_status(
                state="ready",
                detail="Local Ollama runtime detected on 127.0.0.1:11434.",
                gguf_path=str(gguf_path() or ""),
            )
            return
        if gguf_path():
            _write_status(
                state="ready",
                detail="Local weights already present.",
                gguf_path=str(gguf_path()),
            )
            return
        if frozen():
            try:
                import llama_cpp  # noqa: F401
            except Exception:
                _write_status(
                    state="error",
                    detail=(
                        "Packaged Focalize uses Ollama on 127.0.0.1:11434 when available, "
                        "or local extraction fallback."
                    ),
                )
                return
        if _thread and _thread.is_alive():
            return
        status = read_status()
        if status.get("state") != "provisioning":
            _write_status(state="provisioning", detail="Starting first-run weight download…")
        _thread = threading.Thread(target=provision_sync, name="focalize-provision", daemon=True)
        _thread.start()
