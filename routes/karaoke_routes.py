from datetime import datetime, timezone
from flask import Blueprint, request, jsonify
from bson import ObjectId
from pymongo.errors import DuplicateKeyError
from utilities.answers import Fail, report_errors
from utilities.models import create_karaoke_session, is_admin_password, is_guessable, is_valid_new_id, live_session, \
    public_session, sent_text, MAX_PASSWORD_LENGTH
from utilities.db import get_mongo
from utilities.security import admin_required, hit, issue_admin_token, rate_limit, session_key, too_many_requests
from utilities.stage import load_session, settled

WRONG_CODE_LIMIT = (40, 600)  # wrong codes, seconds
SESSION_LOGIN_LIMIT = (50, 3600)  # still holds if IPs are rotated or faked

# Create blueprint for karaoke session routes
karaoke_bp = Blueprint('karaoke', __name__)
report_errors(karaoke_bp)


@karaoke_bp.route("/sessions/<session_id>", methods=["GET"])
def get_session(session_id):
    """Get a specific karaoke session"""
    return jsonify({
        "success": True,
        "data": public_session(load_session(session_id))
    })


@karaoke_bp.route("/sessions/by-code/<access_code>", methods=["GET"])
def get_session_by_code(access_code):
    """Get a karaoke session by its access code"""
    # Validate access code format
    if len(access_code) != 6:
        raise Fail("code_invalid", "Access code must be 6 characters")

    # The code is all a guest needs, so wrong ones are limited. Right ones never count, which
    # lets a whole room join from one address. Pages that are already open use the session ID.
    wait = hit("wrong-code", *WRONG_CODE_LIMIT, count=False)
    if wait:
        return too_many_requests(wait, "too_many_wrong_codes", "Too many wrong codes from this network.")

    session = get_mongo().db.karaoke.find_one({
        "access_code": access_code.upper(),
        "expires_at": {"$gt": datetime.now(timezone.utc)}
    })

    if not session:
        hit("wrong-code", *WRONG_CODE_LIMIT)
        raise Fail("session_not_found", "Session not found with this access code", 404)

    return jsonify({
        "success": True,
        "data": public_session(settled(session))
    })


def session_created(session, password):
    """Whoever creates a session hosts it at once. A repeated request may name a session that
    already exists, and guests know its ID, so the password has to be right. Those checks share
    the limit of the host login."""
    data = {"id": str(session["_id"]), **public_session(session)}
    if password is None or (not hit("login-session", *SESSION_LOGIN_LIMIT, key=lambda: str(session["_id"]))
                            and is_admin_password(session, password)):
        token, expires_at = issue_admin_token(session)
        data.update(admin_token=token, admin_token_expires_at=expires_at.isoformat())
    return jsonify({
        "success": True,
        "data": data,
        "message": "Session created successfully"
    }), 201


@karaoke_bp.route("/sessions", methods=["POST"])
@rate_limit("create-session", 10, 3600, code="too_many_sessions")
def create_session():
    """Create a new karaoke session"""
    data = request.get_json()
    title = sent_text(data, "title")
    password = sent_text(data, "admin_password")

    if not title:
        raise Fail("title_required", "Title is required")

    if not password:
        raise Fail("password_required", "Admin password is required")

    if len(password) > MAX_PASSWORD_LENGTH:
        raise Fail("password_too_long", f"Admin password must be {MAX_PASSWORD_LENGTH} characters or less")

    if len(title) > 100:
        raise Fail("title_too_long", "Title must be 100 characters or less")

    mongo = get_mongo()

    session_id = data.get("id")
    if not is_valid_new_id(session_id):
        raise Fail("invalid_id", "Invalid session ID format")

    def already_created():
        """The session from an earlier try of this same request, whose answer got lost"""
        return session_id and mongo.db.karaoke.find_one(live_session(session_id))

    if earlier := already_created():
        return session_created(earlier, password)

    access_code = sent_text(data, "access_code").upper()

    if access_code:
        # Validate access code format
        if len(access_code) != 6:
            raise Fail("code_invalid", "Access code must be 6 characters")

        if is_guessable(access_code):
            raise Fail("code_too_easy", "That access code is too easy to guess. Please choose another.")

        # Check if access code already exists
        if mongo.db.karaoke.find_one({"access_code": access_code}):
            raise Fail("code_taken", "Access code already exists")

    # Generated codes can collide with one that was taken a moment ago
    for attempt in range(1 if access_code else 5):
        new_session = create_karaoke_session(title, password, mongo.db, access_code=access_code or None,
                                             session_id=session_id)
        try:
            mongo.db.karaoke.insert_one(new_session)
            return session_created(new_session, None)
        except DuplicateKeyError:
            if earlier := already_created():
                return session_created(earlier, password)

    if access_code:
        raise Fail("code_taken", "Access code already exists")
    raise Fail("server_error", "Unable to generate unique access code. Please try again.", 500)


@karaoke_bp.route("/sessions/<session_id>/login", methods=["POST"])
@rate_limit("login-ip", 5, 60, code="too_many_logins")
@rate_limit("login-session", *SESSION_LOGIN_LIMIT, key=session_key, code="too_many_logins")
def admin_login(session_id):
    """Exchange the admin password for a temporary admin token"""
    if not ObjectId.is_valid(session_id):
        raise Fail("invalid_id", "Invalid session ID format")

    password = sent_text(request.get_json(silent=True), "password")
    if not password:
        raise Fail("password_required", "Admin password is required")

    session = load_session(session_id)
    if len(password) > MAX_PASSWORD_LENGTH or not is_admin_password(session, password):
        raise Fail("wrong_password", "Incorrect admin password", 401)

    token, expires_at = issue_admin_token(session)
    return jsonify({
        "success": True,
        "data": {"token": token, "expires_at": expires_at.isoformat()}
    })


@karaoke_bp.route("/sessions/<session_id>", methods=["PUT"])
@admin_required
def update_session(session_id):
    """Update a karaoke session"""
    title = sent_text(request.get_json(), "title")

    if not title:
        raise Fail("title_required", "Title is required")

    if len(title) > 100:
        raise Fail("title_too_long", "Title must be 100 characters or less")

    get_mongo().db.karaoke.update_one(live_session(session_id), {"$set": {"title": title}})

    return jsonify({
        "success": True,
        "data": public_session(load_session(session_id)),
        "message": "Session updated successfully"
    })


@karaoke_bp.route("/sessions/<session_id>", methods=["DELETE"])
@admin_required
def delete_session(session_id):
    """Delete a karaoke session"""
    result = get_mongo().db.karaoke.delete_one(live_session(session_id))

    if result.deleted_count == 0:
        raise Fail("session_not_found", "Session not found", 404)

    return jsonify({
        "success": True,
        "message": "Session deleted successfully"
    })
