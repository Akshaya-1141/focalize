"""Double-click entry for Windows: local FastAPI on 127.0.0.1:4321 only."""

from __future__ import annotations

import socket
import sys
import threading
import traceback
import urllib.request
import webbrowser

HOST = "127.0.0.1"
PORT = 4321
URL = f"http://{HOST}:{PORT}/"


def _alert(title: str, text: str) -> None:
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(0, text, title, 0x00000010)
    except Exception:
        print(f"{title}: {text}", file=sys.stderr)


def _already_up() -> bool:
    try:
        with urllib.request.urlopen(f"http://{HOST}:{PORT}/api/health", timeout=1.5) as resp:
            return resp.status == 200
    except Exception:
        return False


def _port_taken() -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex((HOST, PORT)) == 0


def _open_browser() -> None:
    webbrowser.open(URL)


def _run_self_check() -> int:
    import json

    mods = (
        "fastapi",
        "uvicorn",
        "pypdf",
        "pdfplumber",
        "docx",
        "openpyxl",
        "cryptography",
        "keyring",
        "huggingface_hub",
        "llama_cpp",
    )
    status = {}
    ok = True
    for name in mods:
        try:
            __import__(name)
            status[name] = "ok"
        except Exception as exc:
            status[name] = f"error: {exc}"
            ok = False
    print(json.dumps({"ok": ok, "modules": status}, indent=2))
    return 0 if ok else 1


def _run_setup() -> int:
    from modules.provision import ensure_model_setup

    print("Focalize Setup: checking local offline AI model...")
    res = ensure_model_setup()
    print(f"Status: {res.get('state')} - {res.get('detail')}")
    return 0 if res.get("state") == "ready" else 1


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if "--self-check" in args:
        return _run_self_check()
    if "--setup" in args:
        return _run_setup()

    if _already_up():
        _open_browser()
        return 0
    if _port_taken():
        _alert(
            "Focalize",
            f"Port {PORT} is already in use on {HOST}, and it is not Focalize. "
            "Close that program, then open Focalize.exe again.",
        )
        return 1

    from server import app
    import uvicorn

    threading.Timer(0.8, _open_browser).start()
    uvicorn.run(
        app,
        host=HOST,
        port=PORT,
        log_level="info",
        access_log=False,
        proxy_headers=False,
        forwarded_allow_ips="none",
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:
        _alert("Focalize failed to start", traceback.format_exc()[-1500:])
        raise
