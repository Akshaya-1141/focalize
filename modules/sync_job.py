from __future__ import annotations

import socket
import threading
import time
from typing import Any

from modules import database as db
from modules.ai_engine import CONCISE_STYLE, ai_ready
from modules.credentials import delete_secret, load_secret, save_secret
from modules.fetcher import IMAP_PRESETS, ParsedMail, fetch_imap, verify_login
from modules.pipeline import process_message

_lock = threading.Lock()
_upgrade_started = False
_priority_keys: list[tuple[str, str, str]] = []
_gens: dict[str, int] = {}
_states: dict[str, dict[str, Any]] = {}


def _default_state() -> dict[str, Any]:
    return {
        "status": "idle",
        "phase": "",
        "current": 0,
        "total": 0,
        "detail": "",
        "fetched": 0,
        "added": 0,
        "skipped": 0,
        "inbox_total": 0,
        "error": "",
        "connected": False,
        "username": "",
        "needs_password": False,
    }


def snapshot(owner_user: str = "") -> dict[str, Any]:
    with _lock:
        return dict(_states.get(owner_user) or _default_state())


def _set_for(owner_user: str, **kwargs: Any) -> None:
    with _lock:
        state = _states.setdefault(owner_user, _default_state())
        state.update(kwargs)


def _current_gen(owner_user: str) -> int:
    with _lock:
        return _gens.get(owner_user, 0)


def _bump_gen(owner_user: str) -> int:
    with _lock:
        nxt = _gens.get(owner_user, 0) + 1
        _gens[owner_user] = nxt
        return nxt


def _any_sync_running() -> bool:
    with _lock:
        return any(st.get("status") == "running" for st in _states.values())


def _clear_priority_for(owner_user: str) -> None:
    with _lock:
        _priority_keys[:] = [item for item in _priority_keys if item[0] != owner_user]


def _pop_priority_key(
    owner_user: str | None = None, mailbox_user: str | None = None
) -> tuple[str, str, str] | None:
    with _lock:
        if owner_user is None:
            return _priority_keys.pop(0) if _priority_keys else None
        for idx, item in enumerate(_priority_keys):
            if item[0] == owner_user and (mailbox_user is None or item[1] == mailbox_user):
                return _priority_keys.pop(idx)
        return None


def mailbox_status_payload(owner_user: str = "") -> dict[str, Any]:
    user = (db.get_user_setting(owner_user, "imap_user") or "").strip()
    preset = db.get_user_setting(owner_user, "imap_preset") or "Gmail"
    host, port = IMAP_PRESETS.get(preset, IMAP_PRESETS["Gmail"])
    stored, _backend = load_secret(user) if user else (None, "none")
    connected = (db.get_user_setting(owner_user, "mailbox_connected") or "") == "1"
    job = snapshot(owner_user)
    is_connected = bool(user) and connected and not job.get("needs_password")
    return {
        "connected": is_connected,
        "username": user,
        "preset": preset,
        "host": host,
        "port": port,
        "has_stored_secret": bool(stored),
        "needs_password": bool(job.get("needs_password")) or (not is_connected and not stored),
        "presets": {name: {"host": h, "port": p} for name, (h, p) in IMAP_PRESETS.items()},
        "sync": {
            "status": job.get("status"),
            "phase": job.get("phase"),
            "current": job.get("current"),
            "total": job.get("total"),
            "detail": job.get("detail"),
            "fetched": job.get("fetched"),
            "added": job.get("added"),
            "skipped": job.get("skipped"),
            "inbox_total": job.get("inbox_total"),
            "error": job.get("error"),
        },
    }


def prioritize_upgrade(
    message_id: str, owner_user: str = "", mailbox_user: str = ""
) -> None:
    """Queue a user-opened message to be AI-summarized next."""
    if not message_id:
        return
    key = (owner_user, mailbox_user, message_id)
    with _lock:
        if key in _priority_keys:
            _priority_keys.remove(key)
        _priority_keys.insert(0, key)
    start_background_upgrade()


def start_background_upgrade() -> None:
    """Silently upgrade stale/heuristic emails in SQLite using the local AI model."""
    global _upgrade_started
    with _lock:
        if _upgrade_started:
            return
        _upgrade_started = True

    def worker() -> None:
        time.sleep(0.5)
        while True:
            if _any_sync_running():
                time.sleep(2.0)
                continue
            if not ai_ready():
                time.sleep(10.0)
                continue
            prio = _pop_priority_key()
            if prio:
                p_owner, p_mailbox, p_id = prio
                row = db.get_email(p_id, owner_user=p_owner, mailbox_user=p_mailbox)
                if row and db.needs_slm_upgrade(
                    p_id, owner_user=p_owner, mailbox_user=p_mailbox
                ):
                    db.refresh_concise_summary(row, allow_ai=True)
                continue
            stale = db.list_stale_ai_emails(limit=10)
            if not stale:
                time.sleep(3.0)
                continue
            progressed = 0
            for row in stale:
                if _any_sync_running():
                    break
                with _lock:
                    has_prio = bool(_priority_keys)
                if has_prio or not ai_ready():
                    break
                r_owner = str(row.get("owner_user") or "")
                r_mailbox = str(row.get("mailbox_user") or "")
                if r_owner:
                    active_mail = (db.get_user_setting(r_owner, "imap_user") or "").strip()
                    if active_mail.lower() != r_mailbox.lower():
                        continue
                updated = db.refresh_concise_summary(row, allow_ai=True)
                if (updated.get("engine_backend") or "") != "heuristic":
                    progressed += 1
            if progressed == 0:
                time.sleep(10.0)

    threading.Thread(target=worker, name="focalize-ai-upgrade", daemon=True).start()


def _run_fetch(
    host: str,
    port: int,
    username: str,
    password: str,
    limit: int | None,
    *,
    owner_user: str,
    gen: int,
) -> None:
    def cancelled() -> bool:
        return _current_gen(owner_user) != gen

    def on_progress(phase: str, current: int, total: int, detail: str) -> None:
        if cancelled():
            return
        _set_for(
            owner_user,
            status="running",
            phase=phase,
            current=current,
            total=total,
            detail=detail,
        )

    db.purge_demo_emails()
    skip = db.list_message_ids(owner_user=owner_user, mailbox_user=username)
    scope = db.attachment_scope(owner_user, username)
    streamed = {"added": 0}

    def on_mail(mail: ParsedMail) -> None:
        if cancelled():
            return
        process_message(
            mail,
            CONCISE_STYLE,
            source="imap",
            use_slm=False,
            owner_user=owner_user,
            mailbox_user=username,
        )
        streamed["added"] += 1
        _set_for(
            owner_user,
            status="running",
            phase="fetching",
            added=streamed["added"],
            fetched=streamed["added"],
            connected=True,
            username=username,
            needs_password=False,
            error="",
        )

    mails, inbox_total, skipped_ids = fetch_imap(
        host,
        port,
        username,
        password,
        skip_ids=skip,
        installed_at=db.installed_at(),
        manual_limit=limit,
        on_progress=on_progress,
        scope=scope,
        defer_vision=True,
        on_mail=on_mail,
        should_stop=cancelled,
    )
    if cancelled():
        return

    added = streamed["added"]
    skipped = skipped_ids
    stale = db.list_stale_ai_emails(
        limit=max(len(mails), 200),
        owner_user=owner_user,
        mailbox_user=username,
    )
    total_ai = len(stale)
    _set_for(
        owner_user,
        status="running",
        phase="summarizing",
        current=0,
        total=total_ai,
        detail="Writing AI summaries" if total_ai else "Inbox updated",
        added=added,
        skipped=skipped,
        fetched=len(mails),
        inbox_total=inbox_total,
        connected=True,
        username=username,
        needs_password=False,
        error="",
    )

    if total_ai and ai_ready():
        done_ai = 0
        seen_ai: set[str] = set()
        queue_ids = [str(r["message_id"]) for r in stale if r.get("message_id")]
        while True:
            if cancelled():
                return
            prio = _pop_priority_key(owner_user, username)
            nxt_id = prio[2] if prio else ""
            while not nxt_id and queue_ids:
                cand = queue_ids.pop(0)
                if cand not in seen_ai:
                    nxt_id = cand
            if not nxt_id:
                break
            if nxt_id in seen_ai:
                continue
            seen_ai.add(nxt_id)
            row = db.get_email(nxt_id, owner_user=owner_user, mailbox_user=username)
            if row and db.needs_slm_upgrade(
                nxt_id, owner_user=owner_user, mailbox_user=username
            ):
                db.refresh_concise_summary(row, allow_ai=True)
            done_ai += 1
            if not cancelled():
                _set_for(
                    owner_user,
                    phase="summarizing",
                    current=min(done_ai, total_ai),
                    total=total_ai,
                    detail=f"Summary {min(done_ai, total_ai)} of {total_ai}",
                )
        if cancelled():
            return
        db.reclassify_stored(owner_user=owner_user, mailbox_user=username)

    if cancelled():
        return
    _set_for(
        owner_user,
        status="done",
        phase="done",
        detail="Inbox updated",
        current=total_ai,
        total=total_ai,
        added=added,
        skipped=skipped,
        fetched=len(mails),
        inbox_total=inbox_total,
        connected=True,
        username=username,
        error="",
    )


def _is_network_error(exc: Exception) -> bool:
    if isinstance(exc, (socket.gaierror, TimeoutError, ConnectionError)):
        return True
    text = str(exc).lower()
    return any(
        tok in text
        for tok in (
            "getaddrinfo",
            "11001",
            "11002",
            "11004",
            "name or service not known",
            "temporary failure in name resolution",
            "network is unreachable",
            "timed out",
            "connection refused",
            "connection reset",
            "eof occurred",
        )
    )


def _imap_friendly_error(preset: str, exc: Exception) -> str:
    if _is_network_error(exc):
        return (
            f"Offline or DNS unreachable for {preset} — showing saved mail. "
            "Check your internet connection and click Retry."
        )
    text = str(exc).lower()
    auth = any(
        word in text
        for word in ("auth", "login", "credential", "password", "application-specific", "web login")
    )
    if auth and preset == "Gmail":
        return (
            "Gmail rejected this login. Use a 16-character App Password from "
            "Google Account -> Security -> 2-Step Verification -> App passwords "
            "(normal Gmail passwords will not work)."
        )
    if auth and preset == "Yahoo":
        return (
            "Yahoo rejected this login. Create an app password in Yahoo Account "
            "Security and paste it here."
        )
    if auth and preset == "Outlook":
        return (
            "Outlook rejected this login. Use an Outlook app password with spaces removed "
            "(Microsoft often blocks basic IMAP passwords)."
        )
    if auth:
        return "Mailbox login failed. Use your provider app password, not your regular password."
    return str(exc) or "Could not reach the mailbox."


def start_sync(
    *,
    preset: str,
    username: str,
    password: str,
    limit: int | None,
    store_secret: bool,
    verify_now: bool = False,
    force: bool = False,
    owner_user: str = "",
) -> dict[str, Any]:
    if preset not in IMAP_PRESETS:
        raise ValueError("Choose Gmail, Outlook, or Yahoo.")
    host, port = IMAP_PRESETS[preset]
    username = username.strip()
    password = (password or "").replace(" ", "").replace("\t", "")
    if not password:
        stored, _backend = load_secret(username)
        password = (stored or "").replace(" ", "")
    if not username or not password:
        raise ValueError("Email and app password are required.")

    old_user = (db.get_user_setting(owner_user, "imap_user") or "").strip()

    if verify_now:
        try:
            verify_login(host, port, username, password)
        except Exception as exc:
            raise ValueError(_imap_friendly_error(preset, exc)) from exc
        if store_secret:
            save_secret(username, password)
        if old_user and old_user.lower() != username.lower():
            db.clear_mailbox_emails(owner_user)
            _clear_priority_for(owner_user)
        db.set_user_setting(owner_user, "imap_host", host)
        db.set_user_setting(owner_user, "imap_port", str(port))
        db.set_user_setting(owner_user, "imap_user", username)
        db.set_user_setting(owner_user, "imap_preset", preset)
        db.set_user_setting(owner_user, "mailbox_connected", "1")

    with _lock:
        cur = _states.get(owner_user) or _default_state()
        if cur.get("status") == "running" and not force:
            return dict(cur)
        my_gen = _gens.get(owner_user, 0) + 1
        _gens[owner_user] = my_gen
        _states[owner_user] = {
            **_default_state(),
            "status": "running",
            "phase": "connecting",
            "detail": "Signing in to mailbox" if not verify_now else "Connected — syncing inbox",
            "connected": verify_now,
            "username": username,
        }

    def worker() -> None:
        try:
            if not verify_now:
                verify_login(host, port, username, password)
                if _current_gen(owner_user) != my_gen:
                    return
                if store_secret:
                    save_secret(username, password)
                if old_user and old_user.lower() != username.lower():
                    db.clear_mailbox_emails(owner_user)
                    _clear_priority_for(owner_user)
                db.set_user_setting(owner_user, "imap_host", host)
                db.set_user_setting(owner_user, "imap_port", str(port))
                db.set_user_setting(owner_user, "imap_user", username)
                db.set_user_setting(owner_user, "imap_preset", preset)
                db.set_user_setting(owner_user, "mailbox_connected", "1")
            if _current_gen(owner_user) != my_gen:
                return
            _set_for(
                owner_user,
                connected=True,
                needs_password=False,
                username=username,
                error="",
            )
            _run_fetch(host, port, username, password, limit, owner_user=owner_user, gen=my_gen)
        except Exception as exc:
            if _current_gen(owner_user) != my_gen:
                return
            friendly = _imap_friendly_error(preset, exc)
            net_err = _is_network_error(exc)
            text = str(exc).lower()
            auth = (not net_err) and any(
                word in text
                for word in ("auth", "login", "credential", "password", "application-specific")
            )
            if auth:
                delete_secret(username)
                db.set_user_setting(owner_user, "mailbox_connected", "0")
                _set_for(owner_user, needs_password=True, connected=False)
            _set_for(
                owner_user,
                status="error",
                phase="error",
                error=friendly,
                detail="Offline or DNS unreachable" if net_err else "Mailbox sign-in failed",
            )

    threading.Thread(target=worker, daemon=True).start()
    return snapshot(owner_user)


def resume_if_possible(
    limit: int | None = 200, *, owner_user: str = ""
) -> dict[str, Any]:
    user = (db.get_user_setting(owner_user, "imap_user") or "").strip()
    preset = db.get_user_setting(owner_user, "imap_preset") or "Gmail"
    connected = (db.get_user_setting(owner_user, "mailbox_connected") or "") == "1"
    if not user or not connected:
        _set_for(
            owner_user,
            needs_password=True,
            connected=False,
            status="idle",
            username="",
        )
        return snapshot(owner_user)
    stored, _backend = load_secret(user)
    if not stored:
        _set_for(owner_user, needs_password=True, connected=False, status="idle")
        db.set_user_setting(owner_user, "mailbox_connected", "0")
        return snapshot(owner_user)
    try:
        return start_sync(
            preset=preset if preset in IMAP_PRESETS else "Gmail",
            username=user,
            password=stored,
            limit=limit,
            store_secret=True,
            owner_user=owner_user,
        )
    except ValueError:
        _set_for(owner_user, needs_password=True, connected=False)
        return snapshot(owner_user)


def stop_owner(owner_user: str = "") -> None:
    _bump_gen(owner_user)
    _clear_priority_for(owner_user)
    _set_for(owner_user, status="idle", phase="", detail="")


def dismiss_error(owner_user: str = "") -> None:
    cur = snapshot(owner_user)
    if cur.get("status") == "error" or cur.get("error"):
        _set_for(owner_user, status="idle", phase="", error="", detail="")


def disconnect(owner_user: str = "") -> None:
    _bump_gen(owner_user)
    _clear_priority_for(owner_user)
    user = (db.get_user_setting(owner_user, "imap_user") or "").strip()
    if user:
        delete_secret(user)
    db.set_user_setting(owner_user, "imap_user", "")
    db.set_user_setting(owner_user, "mailbox_connected", "0")
    db.clear_mailbox_emails(owner_user)
    _set_for(
        owner_user,
        status="idle",
        phase="",
        current=0,
        total=0,
        fetched=0,
        added=0,
        skipped=0,
        inbox_total=0,
        connected=False,
        needs_password=True,
        username="",
        error="",
        detail="",
    )
