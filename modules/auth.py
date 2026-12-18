from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from typing import Any

from modules import database as db

ITERATIONS = 210_000
SESSION_COOKIE = "focalize_session"


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, ITERATIONS)
    return f"{salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt_hex, dk_hex = stored.split("$", 1)
        salt = bytes.fromhex(salt_hex)
    except ValueError:
        return False
    candidate = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, ITERATIONS)
    return hmac.compare_digest(candidate.hex(), dk_hex)


def normalize_username(raw: str) -> str:
    return raw.strip().lower()


def signup(username: str, password: str) -> dict[str, Any]:
    name = normalize_username(username)
    if len(name) < 3:
        raise ValueError("Username must be at least 3 characters.")
    if " " in name:
        raise ValueError("Username cannot contain spaces.")
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters.")
    user = db.create_local_user(name, hash_password(password))
    token = secrets.token_urlsafe(32)
    db.create_session(int(user["id"]), token)
    return {"id": user["id"], "username": user["username"], "token": token}


def signin(username: str, password: str) -> dict[str, Any]:
    name = normalize_username(username)
    user = db.get_local_user_by_name(name)
    if not user or not verify_password(password, user["password_hash"]):
        raise ValueError("Wrong username or password.")
    token = secrets.token_urlsafe(32)
    db.create_session(int(user["id"]), token)
    return {"id": user["id"], "username": user["username"], "token": token}
