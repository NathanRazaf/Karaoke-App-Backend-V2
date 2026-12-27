from datetime import datetime, timezone
from flask import Blueprint, request, jsonify
from bson import ObjectId
from pymongo.errors import PyMongoError, DuplicateKeyError
from utilities.models import create_karaoke_session, is_admin_password, is_guessable, is_valid_new_id, live_session, \
    public_session, MAX_PASSWORD_LENGTH
from utilities.db import get_mongo
from utilities.security import admin_required, hit, issue_admin_token, rate_limit, session_key, too_many_requests

WRONG_CODE_LIMIT = (40, 600)  # wrong codes, seconds

# Create blueprint for karaoke session routes
karaoke_bp = Blueprint('karaoke', __name__)


@karaoke_bp.route("/sessions/<session_id>", methods=["GET"])
def get_session(session_id):
    """Get a specific karaoke session"""
    try:
        if not ObjectId.is_valid(session_id):
            return jsonify({
                "success": False,
                "error": "Invalid session ID format"
            }), 400

        mongo = get_mongo()
        session = mongo.db.karaoke.find_one(live_session(session_id))

        if not session:
            return jsonify({
                "success": False,
                "error": "Session not found"
            }), 404

        return jsonify({
            "success": True,
            "data": public_session(session)
        })
    except PyMongoError as e:
        return jsonify({
            "success": False,
            "error": f"Database error: {str(e)}"
        }), 500
    except Exception as e:
        return jsonify({
            "success": False,
            "error": f"Unexpected error: {str(e)}"
        }), 500


@karaoke_bp.route("/sessions/by-code/<access_code>", methods=["GET"])
def get_session_by_code(access_code):
    """Get a karaoke session by its access code"""
    try:
        # Validate access code format
        if len(access_code) != 6:
            return jsonify({
                "success": False,
                "error": "Access code must be 6 characters"
            }), 400

        # The code is all a guest needs, so wrong ones are limited. Right ones never count, which
        # lets a whole room join from one address. Pages that are already open use the session ID.
        wait = hit("wrong-code", *WRONG_CODE_LIMIT, count=False)
        if wait:
            return too_many_requests(wait, "Too many wrong codes from this network.")

        mongo = get_mongo()
        session = mongo.db.karaoke.find_one({
            "access_code": access_code.upper(),
            "expires_at": {"$gt": datetime.now(timezone.utc)}
        })

        if not session:
            hit("wrong-code", *WRONG_CODE_LIMIT)
            return jsonify({
                "success": False,
                "error": "Session not found with this access code"
            }), 404

        return jsonify({
            "success": True,
            "data": public_session(session)
        })
    except PyMongoError as e:
        return jsonify({
            "success": False,
            "error": f"Database error: {str(e)}"
        }), 500
    except Exception as e:
        return jsonify({
            "success": False,
            "error": f"Unexpected error: {str(e)}"
        }), 500


def session_created(session):
    return jsonify({
        "success": True,
        "data": {"id": str(session["_id"]), **public_session(session)},
        "message": "Session created successfully"
    }), 201


@karaoke_bp.route("/sessions", methods=["POST"])
@rate_limit("create-session", 10, 3600)
def create_session():
    """Create a new karaoke session"""
    try:
        data = request.get_json()

        if not data:
            return jsonify({
                "success": False,
                "error": "No JSON data provided"
            }), 400

        title = data.get("title", "").strip()

        if not title:
            return jsonify({
                "success": False,
                "error": "Title is required"
            }), 400

        password = data.get("admin_password", "").strip()

        if not password:
            return jsonify({
                "success": False,
                "error": "Admin password is required"
            }), 400

        if len(password) > MAX_PASSWORD_LENGTH:
            return jsonify({
                "success": False,
                "error": f"Admin password must be {MAX_PASSWORD_LENGTH} characters or less"
            }), 400

        if len(title) > 100:
            return jsonify({
                "success": False,
                "error": "Title must be 100 characters or less"
            }), 400

        mongo = get_mongo()

        session_id = data.get("id")
        if not is_valid_new_id(session_id):
            return jsonify({
                "success": False,
                "error": "Invalid session ID format"
            }), 400

        def already_created():
            """The session from an earlier try of this same request, whose answer got lost"""
            return session_id and mongo.db.karaoke.find_one({"_id": ObjectId(session_id)})

        if earlier := already_created():
            return session_created(earlier)

        access_code = data.get("access_code", "").strip().upper()

        if not access_code:
            # Retry logic for unique access code generation
            max_retries = 5
            for attempt in range(max_retries):
                try:
                    new_session = create_karaoke_session(title, password, mongo.db, session_id=session_id)
                    mongo.db.karaoke.insert_one(new_session)
                    break
                except DuplicateKeyError:
                    if earlier := already_created():
                        return session_created(earlier)
                    if attempt == max_retries - 1:
                        return jsonify({
                            "success": False,
                            "error": "Unable to generate unique access code. Please try again."
                        }), 500
                    continue
        else:
            # Validate access code format
            if len(access_code) != 6:
                return jsonify({
                    "success": False,
                    "error": "Access code must be 6 characters"
                }), 400

            if is_guessable(access_code):
                return jsonify({
                    "success": False,
                    "error": "That access code is too easy to guess. Please choose another."
                }), 400

            # Check if access code already exists
            existing_session = mongo.db.karaoke.find_one({"access_code": access_code})
            if existing_session:
                return jsonify({
                    "success": False,
                    "error": "Access code already exists"
                }), 400

            new_session = create_karaoke_session(title, password, mongo.db, access_code=access_code,
                                                 session_id=session_id)
            try:
                mongo.db.karaoke.insert_one(new_session)
            except DuplicateKeyError:
                if earlier := already_created():
                    return session_created(earlier)
                return jsonify({
                    "success": False,
                    "error": "Access code already exists"
                }), 400

        return session_created(new_session)
    except PyMongoError as e:
        return jsonify({
            "success": False,
            "error": f"Database error: {str(e)}"
        }), 500
    except Exception as e:
        return jsonify({
            "success": False,
            "error": f"Unexpected error: {str(e)}"
        }), 500


@karaoke_bp.route("/sessions/<session_id>/login", methods=["POST"])
@rate_limit("login-ip", 5, 60)
@rate_limit("login-session", 50, 3600, key=session_key)  # still holds if IPs are rotated or faked
def admin_login(session_id):
    """Exchange the admin password for a temporary admin token"""
    try:
        if not ObjectId.is_valid(session_id):
            return jsonify({
                "success": False,
                "error": "Invalid session ID format"
            }), 400

        data = request.get_json(silent=True)
        password = data.get("password") if isinstance(data, dict) else None
        if not isinstance(password, str) or not password.strip():
            return jsonify({
                "success": False,
                "error": "Admin password is required"
            }), 400

        mongo = get_mongo()
        session = mongo.db.karaoke.find_one(live_session(session_id))
        if not session:
            return jsonify({
                "success": False,
                "error": "Session not found"
            }), 404

        password = password.strip()
        if len(password) > MAX_PASSWORD_LENGTH or \
                not is_admin_password(session, password):
            return jsonify({
                "success": False,
                "error": "Incorrect admin password"
            }), 401

        token, expires_at = issue_admin_token(session)
        return jsonify({
            "success": True,
            "data": {"token": token, "expires_at": expires_at.isoformat()}
        })
    except PyMongoError as e:
        return jsonify({
            "success": False,
            "error": f"Database error: {str(e)}"
        }), 500


@karaoke_bp.route("/sessions/<session_id>", methods=["PUT"])
@admin_required
def update_session(session_id):
    """Update a karaoke session"""
    try:
        if not ObjectId.is_valid(session_id):
            return jsonify({
                "success": False,
                "error": "Invalid session ID format"
            }), 400

        data = request.get_json()

        if not data:
            return jsonify({
                "success": False,
                "error": "No JSON data provided"
            }), 400

        title = data.get("title", "").strip()

        if not title:
            return jsonify({
                "success": False,
                "error": "Title is required"
            }), 400

        if len(title) > 100:
            return jsonify({
                "success": False,
                "error": "Title must be 100 characters or less"
            }), 400

        mongo = get_mongo()
        result = mongo.db.karaoke.update_one(
            live_session(session_id),
            {"$set": {"title": title}}
        )

        if result.matched_count == 0:
            return jsonify({
                "success": False,
                "error": "Session not found"
            }), 404

        # Get updated session
        updated_session = mongo.db.karaoke.find_one(live_session(session_id))

        return jsonify({
            "success": True,
            "data": public_session(updated_session),
            "message": "Session updated successfully"
        })
    except PyMongoError as e:
        return jsonify({
            "success": False,
            "error": f"Database error: {str(e)}"
        }), 500
    except Exception as e:
        return jsonify({
            "success": False,
            "error": f"Unexpected error: {str(e)}"
        }), 500


@karaoke_bp.route("/sessions/<session_id>", methods=["DELETE"])
@admin_required
def delete_session(session_id):
    """Delete a karaoke session"""
    try:
        if not ObjectId.is_valid(session_id):
            return jsonify({
                "success": False,
                "error": "Invalid session ID format"
            }), 400

        mongo = get_mongo()
        result = mongo.db.karaoke.delete_one(live_session(session_id))

        if result.deleted_count == 0:
            return jsonify({
                "success": False,
                "error": "Session not found"
            }), 404

        return jsonify({
            "success": True,
            "message": "Session deleted successfully"
        })
    except PyMongoError as e:
        return jsonify({
            "success": False,
            "error": f"Database error: {str(e)}"
        }), 500
    except Exception as e:
        return jsonify({
            "success": False,
            "error": f"Unexpected error: {str(e)}"
        }), 500