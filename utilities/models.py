"""What sessions and songs look like, in the database and in answers"""
from datetime import datetime, timedelta, timezone
import re
import secrets
from bson import ObjectId
from flask import request
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

MAX_PASSWORD_LENGTH = 50

# OWASP's minimum for Argon2id. It takes far less CPU than scrypt or PBKDF2 of the same strength,
# which matters on a tenth of a CPU. Don't lower these.
password_hasher = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1)


def is_admin_password(session, password):
    try:
        return password_hasher.verify(session["admin_password_hash"], password)
    except (VerificationError, InvalidHashError):
        return False


def sent_text(data, field):
    """A text field of a request, without spaces around it. Anything that isn't text counts as empty."""
    value = data.get(field) if isinstance(data, dict) else None
    return value.strip() if isinstance(value, str) else ""


def is_valid_new_id(value):
    """Pages may choose the ID of what they create, so that a repeated request can be recognised"""
    return value is None or (isinstance(value, str) and ObjectId.is_valid(value))


def is_guessable(code):
    """Codes that someone guessing would try first: 111111, 121212, 123123, 123456, 654321..."""
    return len(set(code)) <= 2 or code[:3] == code[3:] or code in "01234567890" or code in "09876543210"


def generate_access_code(mongo_db, max_attempts=100):
    """Generate a unique 6-digit access code"""
    for _ in range(max_attempts):
        code = f"{secrets.randbelow(10 ** 6):06d}"
        if not is_guessable(code) and not mongo_db.karaoke.find_one({"access_code": code}):
            return code

    # If we couldn't generate a unique code after max_attempts, raise an error
    raise ValueError("Unable to generate unique access code after maximum attempts")


def create_karaoke_item(username, video_url, title, is_completed=False, item_id=None, guest_id=None):
    """Helper function to create a karaoke item"""
    return {
        "id": item_id or str(ObjectId()),
        "username": username,
        "video_url": video_url,
        "title": title,
        "is_completed": is_completed,
        **({"guest_id": guest_id} if guest_id else {})
    }


def guest_id():
    """The random ID of the browser asking. It only marks its own songs as "mine" and gives no rights."""
    value = request.headers.get("X-Guest-Id", "")
    return value if re.fullmatch(r"[0-9a-f]{24,64}", value) else None


def public_item(item):
    """The only song fields that may leave the server. Guest IDs never do."""
    shown = {field: item[field] for field in ("id", "username", "video_url", "title", "is_completed")}
    if item.get("guest_id") and item["guest_id"] == guest_id():
        shown["mine"] = True
    return shown


def public_items(session):
    """Sung songs, the one being sung, the one about to start, then the others in order"""
    starting = (session.get("starting") or {}).get("id")

    def place(item):
        if item["is_completed"]:
            return 0
        return 1 if item["id"] == session.get("now_singing") else 2 if item["id"] == starting else 3
    return [public_item(item) for item in sorted(session.get("items", []), key=place)]


def live_session(session_id):
    """Query for a session that hasn't expired (MongoDB can take a minute to delete expired ones)"""
    return {"_id": ObjectId(session_id), "expires_at": {"$gt": datetime.now(timezone.utc)}}


def public_session(session):
    """The only session fields that may leave the server (never the password hash or tokens)"""
    starting = session.get("starting")
    return {
        "_id": str(session["_id"]),
        "title": session["title"],
        "access_code": session["access_code"],
        "created_at": session["created_at"].isoformat(),
        "expires_at": session["expires_at"].isoformat(),
        "items": public_items(session),
        "now_singing": session.get("now_singing"),
        # Seconds left, not a time: the clocks of phones and computers aren't all right
        "starting": starting and {
            "id": starting["id"],
            "seconds": max(0, round((starting["at"] - datetime.now(timezone.utc)).total_seconds(), 2))
        }
    }


def create_karaoke_session(title, admin_password, mongo_db, access_code=None, items=None, session_id=None):
    """Helper function to create a karaoke session"""
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(hours=24)

    if not access_code:
        access_code = generate_access_code(mongo_db)

    return {
        "_id": ObjectId(session_id),  # a new one if there is none
        "title": title,
        "admin_password_hash": password_hasher.hash(admin_password),
        "created_at": now,
        "expires_at": expires_at,
        "access_code": access_code,
        "items": items or []
    }
