from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any

from fastapi import Cookie, Depends, FastAPI, Header, HTTPException, Query, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel

from modules import auth
from modules import database as db
from modules import sync_job
from modules.ai_engine import CONCISE_STYLE, ai_ready, llama_status
from modules.attachments import load_attachment_file, unlock_stored_attachment
from modules.calendar_export import build_ics
from modules.demo_inbox import load_demo_inbox
from modules.fetcher import IMAP_PRESETS
from modules.paths import resource_root
from modules.pipeline import process_batch
from modules.provision import start_provision_background

app = FastAPI(title="Focalize", docs_url=None, redoc_url=None)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"],
)


@app.middleware("http")
async def _preview_headers(request, call_next):
    response = await call_next(request)
    response.headers.setdefault("Access-Control-Allow-Origin", "*")
    if request.url.path in ("/", "/index.html") or str(
        response.headers.get("content-type", "")
    ).startswith("text/html"):
        response.headers["Cache-Control"] = "no-store, max-age=0"
    return response


class IdBody(BaseModel):
    id: str


class ImapBody(BaseModel):
    username: str = ""
    password: str = ""
    preset: str = "Gmail"
    backfill: int = 200


class AccountBody(BaseModel):
    username: str
    password: str


class PdfPasswordBody(BaseModel):
    id: str
    n: int = 0
    password: str = ""


def _read_token(
    session: str | None = Cookie(default=None, alias=auth.SESSION_COOKIE),
    authorization: str | None = Header(default=None),
) -> str:
    if session:
        return session
    if authorization and authorization.lower().startswith("bearer "):
        return authorization.split(" ", 1)[1].strip()
    return ""


def require_user(token: Annotated[str, Depends(_read_token)]) -> dict[str, Any]:
    user = db.get_user_by_session(token)
    if not user:
        raise HTTPException(401, "Sign in required")
    return user


def _set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        auth.SESSION_COOKIE,
        token,
        httponly=True,
        samesite="lax",
        max_age=60 * 60 * 24 * 30,
        path="/",
    )


@app.on_event("startup")
def _startup() -> None:
    db.init_db()
    db.purge_demo_emails()
    start_provision_background()
    sync_job.start_background_upgrade()


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {"ok": True, "engine": llama_status(), "demo_visible": db.demo_visible()}


@app.get("/api/auth/status")
def auth_status(token: Annotated[str, Depends(_read_token)]) -> dict[str, Any]:
    user = db.get_user_by_session(token)
    return {
        "authenticated": bool(user),
        "username": (user or {}).get("username") or "",
        "has_account": db.has_local_users(),
    }


@app.post("/api/auth/signup")
def auth_signup(body: AccountBody, response: Response) -> dict[str, Any]:
    try:
        session = auth.signup(body.username, body.password)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    _set_session_cookie(response, session["token"])
    return {"authenticated": True, "username": session["username"]}


@app.post("/api/auth/signin")
def auth_signin(body: AccountBody, response: Response) -> dict[str, Any]:
    try:
        session = auth.signin(body.username, body.password)
    except ValueError as exc:
        raise HTTPException(401, str(exc)) from exc
    _set_session_cookie(response, session["token"])
    return {"authenticated": True, "username": session["username"]}


def _mail_scope(user: dict[str, Any]) -> tuple[str, str]:
    owner = str(user.get("username") or "")
    mailbox = (db.get_user_setting(owner, "imap_user") or "").strip() if owner else ""
    return owner, mailbox


@app.post("/api/auth/signout")
def auth_signout(
    response: Response, token: Annotated[str, Depends(_read_token)]
) -> dict[str, Any]:
    if token:
        user = db.get_user_by_session(token)
        if user:
            sync_job.stop_owner(str(user.get("username") or ""))
        db.delete_session(token)
    response.delete_cookie(auth.SESSION_COOKIE, path="/")
    return {"authenticated": False}


@app.get("/api/messages")
def messages(
    _user: Annotated[dict[str, Any], Depends(require_user)],
    folder: str = Query("priority"),
    sort: str = Query("newest"),
    q: str = Query(""),
    date_from: str = Query(""),
    date_to: str = Query(""),
    tz: str = Query(""),
) -> dict[str, Any]:
    owner, mailbox = _mail_scope(_user)
    extra = ""
    if date_from and date_to:
        extra = f" after:{date_from} before:{date_to}"
    elif date_from:
        extra = f" after:{date_from}"
    elif date_to:
        extra = f" before:{date_to}"
    rows = db.query_messages(
        folder,
        sort,
        f"{q} {extra}".strip(),
        tz_name=tz,
        owner_user=owner,
        mailbox_user=mailbox,
    )
    return {"messages": [db.to_heading(r) for r in rows]}


@app.get("/api/dashboard")
def dashboard(
    _user: Annotated[dict[str, Any], Depends(require_user)],
    period: str = Query("weekly"),
    tz: str = Query(""),
) -> dict[str, Any]:
    if period not in {"daily", "weekly", "monthly"}:
        period = "weekly"
    owner, mailbox = _mail_scope(_user)
    return db.dashboard_stats(
        period, tz_name=tz, owner_user=owner, mailbox_user=mailbox
    )


@app.get("/api/message")
def message_detail(
    _user: Annotated[dict[str, Any], Depends(require_user)], id: str = Query(...)
) -> dict[str, Any]:
    owner, mailbox = _mail_scope(_user)
    row = db.get_email(id, owner_user=owner, mailbox_user=mailbox)
    if not row or db.is_sample_row(row):
        raise HTTPException(404, "Not found")
    row = db.refresh_concise_summary(row, allow_ai=False)
    if db.needs_slm_upgrade(id, owner_user=owner, mailbox_user=mailbox) and ai_ready():
        sync_job.prioritize_upgrade(id, owner_user=owner, mailbox_user=mailbox)
    return db.to_detail(row)


@app.post("/api/complete")
def complete(
    body: IdBody, _user: Annotated[dict[str, Any], Depends(require_user)]
) -> dict[str, Any]:
    owner, mailbox = _mail_scope(_user)
    if not db.get_email(body.id, owner_user=owner, mailbox_user=mailbox):
        raise HTTPException(404, "Not found")
    db.set_acknowledged(body.id, True, owner_user=owner, mailbox_user=mailbox)
    row = db.get_email(body.id, owner_user=owner, mailbox_user=mailbox)
    return db.to_detail(row or {})


@app.post("/api/favorite")
def favorite(
    body: IdBody, _user: Annotated[dict[str, Any], Depends(require_user)]
) -> dict[str, Any]:
    owner, mailbox = _mail_scope(_user)
    if not db.get_email(body.id, owner_user=owner, mailbox_user=mailbox):
        raise HTTPException(404, "Not found")
    db.set_favorite(body.id, owner_user=owner, mailbox_user=mailbox)
    row = db.get_email(body.id, owner_user=owner, mailbox_user=mailbox)
    return db.to_detail(row or {})


@app.get("/api/calendar.ics")
def calendar(
    _user: Annotated[dict[str, Any], Depends(require_user)], id: str = Query(...)
) -> Response:
    owner, mailbox = _mail_scope(_user)
    row = db.get_email(id, owner_user=owner, mailbox_user=mailbox)
    if not row:
        raise HTTPException(404, "Not found")
    deadline = row.get("deadline")
    if not deadline or deadline in ("None", "null"):
        raise HTTPException(404, "No deadline")
    payload = build_ics(
        summary=row.get("subject") or "Deadline",
        description=row.get("summary") or "",
        deadline=str(deadline),
        uid_seed=row["message_id"],
    )
    return Response(content=payload, media_type="text/calendar")


@app.get("/api/mailbox")
def mailbox_status(_user: Annotated[dict[str, Any], Depends(require_user)]) -> dict[str, Any]:
    return sync_job.mailbox_status_payload(owner_user=str(_user.get("username") or ""))


@app.post("/api/mailbox/resume")
def resume_mailbox(_user: Annotated[dict[str, Any], Depends(require_user)]) -> dict[str, Any]:
    owner = str(_user.get("username") or "")
    limit = int(db.get_user_setting(owner, "imap_backfill") or "200") or None
    if limit == 0:
        limit = None
    sync_job.resume_if_possible(limit=limit, owner_user=owner)
    return sync_job.mailbox_status_payload(owner_user=owner)


@app.post("/api/mailbox/connect")
def connect_mailbox(
    body: ImapBody, _user: Annotated[dict[str, Any], Depends(require_user)]
) -> dict[str, Any]:
    owner = str(_user.get("username") or "")
    if body.preset not in IMAP_PRESETS:
        raise HTTPException(400, "Choose Gmail, Outlook, or Yahoo.")
    limit = int(body.backfill)
    db.set_user_setting(owner, "imap_backfill", str(limit))
    try:
        sync_job.start_sync(
            preset=body.preset,
            username=body.username,
            password=body.password,
            limit=None if limit == 0 else limit,
            store_secret=True,
            verify_now=True,
            force=True,
            owner_user=owner,
        )
    except ValueError as exc:
        msg = str(exc)
        status_code = 401 if "rejected" in msg.lower() or "password" in msg.lower() else 400
        raise HTTPException(status_code, msg) from exc
    return sync_job.mailbox_status_payload(owner_user=owner)


@app.post("/api/mailbox/disconnect")
def disconnect_mailbox(
    _user: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    owner = str(_user.get("username") or "")
    sync_job.disconnect(owner_user=owner)
    return sync_job.mailbox_status_payload(owner_user=owner)


@app.post("/api/mailbox/dismiss-error")
def dismiss_mailbox_error(
    _user: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    owner = str(_user.get("username") or "")
    sync_job.dismiss_error(owner_user=owner)
    return sync_job.mailbox_status_payload(owner_user=owner)


@app.post("/api/attachment/password")
def unlock_pdf_attachment(
    body: PdfPasswordBody, _user: Annotated[dict[str, Any], Depends(require_user)]
) -> dict[str, Any]:
    owner, mailbox = _mail_scope(_user)
    row = db.get_email(body.id, owner_user=owner, mailbox_user=mailbox)
    if not row or db.is_sample_row(row):
        raise HTTPException(404, "Not found")
    scope = db.attachment_scope(owner, mailbox)
    try:
        records = unlock_stored_attachment(body.id, int(body.n), body.password, scope=scope)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    row = db.apply_attachment_records(
        body.id, records, owner_user=owner, mailbox_user=mailbox
    )
    if not row:
        raise HTTPException(404, "Not found")
    return db.to_detail(row)


@app.get("/api/attachment")
def download_attachment(
    _user: Annotated[dict[str, Any], Depends(require_user)],
    id: str = Query(...),
    n: int = Query(0),
) -> FileResponse:
    owner, mailbox = _mail_scope(_user)
    row = db.get_email(id, owner_user=owner, mailbox_user=mailbox)
    if not row or db.is_sample_row(row):
        raise HTTPException(404, "Attachment not found")
    found = load_attachment_file(id, n, scope=db.attachment_scope(owner, mailbox))
    if not found:
        raise HTTPException(404, "Attachment not found")
    path, filename, ctype = found
    return FileResponse(path, filename=filename, media_type=ctype)


@app.post("/api/dev/load-demo")
def load_demo(_user: Annotated[dict[str, Any], Depends(require_user)]) -> dict[str, Any]:
    owner, mailbox = _mail_scope(_user)
    added, skipped = process_batch(
        load_demo_inbox(),
        CONCISE_STYLE,
        source="demo",
        use_slm=True,
        owner_user=owner,
        mailbox_user=mailbox,
    )
    db.set_demo_visible(True)
    return {"added": added, "skipped": skipped, "demo_visible": True}


NO_STORE = {"Cache-Control": "no-store, max-age=0"}

DIST = resource_root() / "ui" / "dist"
if DIST.is_dir():

    def _safe_dist(path: str) -> Path | None:
        candidate = (DIST / path).resolve()
        try:
            candidate.relative_to(DIST.resolve())
        except ValueError:
            return None
        return candidate if candidate.is_file() else None

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(DIST / "index.html", headers=NO_STORE)

    @app.get("/{path:path}")
    def spa(path: str) -> FileResponse:
        lowered = path.lower()
        if lowered.startswith("api/"):
            raise HTTPException(404, "Not found")
        candidate = _safe_dist(path)
        if candidate:
            return FileResponse(candidate, headers=NO_STORE)
        return FileResponse(DIST / "index.html", headers=NO_STORE)
