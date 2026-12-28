"""Admin tokens and rate limiting."""
import hashlib
import ipaddress
import math
import os
import secrets
import time
from datetime import datetime, timedelta, timezone
from functools import wraps
from threading import Lock

from bson import ObjectId
from flask import request

from utilities.answers import fail
from utilities.db import get_mongo
from utilities.models import live_session

TOKEN_LIFETIME = timedelta(hours=12)
MAX_TOKENS_PER_SESSION = 20  # oldest login is dropped beyond this


def _hash_token(token):
    return hashlib.sha256(token.encode()).hexdigest()


def issue_admin_token(session):
    """Create an admin token for a session. Only its hash is stored."""
    token = secrets.token_urlsafe(32)
    expires_at = min(datetime.now(timezone.utc) + TOKEN_LIFETIME, session["expires_at"])
    get_mongo().db.karaoke.update_one(
        {"_id": session["_id"]},
        {"$push": {"admin_tokens": {
            "$each": [{"hash": _hash_token(token), "expires_at": expires_at}],
            "$slice": -MAX_TOKENS_PER_SESSION,
        }}}
    )
    return token, expires_at


def admin_required(view):
    """Reject the request unless it carries a valid admin token for this session."""
    @wraps(view)
    def wrapper(session_id, *args, **kwargs):
        if not ObjectId.is_valid(session_id):
            return fail("invalid_id", "Invalid session ID format")

        token = request.headers.get("Authorization", "").removeprefix("Bearer ")
        authorized = token and get_mongo().db.karaoke.find_one({
            **live_session(session_id),
            "admin_tokens": {"$elemMatch": {
                "hash": _hash_token(token),
                "expires_at": {"$gt": datetime.now(timezone.utc)},
            }},
        }, {"_id": 1})
        if not authorized:
            return fail("login_required", "Admin login required", 401)
        return view(session_id, *args, **kwargs)
    return wrapper


def client_ip():
    # On Render remote_addr is Render's own proxy. Render's docs don't say which header holds the
    # visitor's address, but tests by others show that its edge always overwrites True-Client-IP,
    # while X-Forwarded-For can be faked. scripts/check_address_limits.py checks this live.
    # Elsewhere visitors could fake this header, so it is only trusted there.
    address = request.remote_addr
    if os.getenv("RENDER"):
        address = request.headers.get("True-Client-IP", address)
    try:
        if ipaddress.ip_address(address).version == 6:
            # One IPv6 connection can pick from billions of addresses, but they share a /64
            return str(ipaddress.ip_network(f"{address}/64", strict=False))
    except ValueError:
        pass
    return address


def session_key():
    return request.view_args["session_id"].lower()  # ObjectIds are case-insensitive


# ponytail: in-memory, so limits are per process and reset on restart.
# Move to a shared store if the app ever runs more than one worker.
_windows = {}  # (name, key) -> (reset time, request count)
_lock = Lock()


def too_many_requests(wait, code="too_many_requests", reason="Too many attempts."):
    delay = f"{wait} seconds" if wait <= 90 else f"{math.ceil(wait / 60)} minutes"
    # In the body too: pages on another site can't read the header
    return *fail(code, f"{reason} Please try again in {delay}.", 429, retry_after=wait), {"Retry-After": str(wait)}


def hit(name, limit, seconds, key=client_ip, count=True):
    """Count a request. Returns 0 if it is within the limit, otherwise the seconds to wait.
    With count=False it only checks."""
    bucket, now = (name, key()), time.monotonic()
    with _lock:
        if len(_windows) > 10_000:
            for old in [b for b, (reset, _) in _windows.items() if reset <= now]:
                del _windows[old]
        reset, used = _windows.get(bucket, (now, 0))
        if reset <= now:
            reset, used = now + seconds, 0
        if count:
            _windows[bucket] = (reset, used + 1)
    return math.ceil(reset - now) if used >= limit else 0


def rate_limit(name, limit, seconds, key=client_ip, code="too_many_requests"):
    """Allow `limit` requests per `seconds` for each key; answer 429 beyond that."""
    def decorator(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            wait = hit(name, limit, seconds, key)
            return too_many_requests(wait, code) if wait else view(*args, **kwargs)
        return wrapper
    return decorator
