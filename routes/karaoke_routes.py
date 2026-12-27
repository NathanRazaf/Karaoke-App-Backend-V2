from datetime import datetime, timezone
from flask import Blueprint, request, jsonify
from bson import ObjectId
from pymongo.errors import PyMongoError, DuplicateKeyError
from werkzeug.security import check_password_hash
from utilities.models import create_karaoke_session, live_session, public_session, MAX_PASSWORD_LENGTH
from utilities.db import get_mongo
from utilities.security import admin_required, issue_admin_token, rate_limit, session_key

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

        mongo = get_mongo()
        session = mongo.db.karaoke.find_one({
            "access_code": access_code.upper(),
            "expires_at": {"$gt": datetime.now(timezone.utc)}
        })

        if not session:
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

        access_code = data.get("access_code", "").strip().upper()

        new_session = None
        result = None

        if not access_code:
            # Retry logic for unique access code generation
            max_retries = 5
            for attempt in range(max_retries):
                try:
                    new_session = create_karaoke_session(title, password, mongo_db=mongo.db)
                    result = mongo.db.karaoke.insert_one(new_session)
                    break
                except DuplicateKeyError:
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

            # Check if access code already exists
            existing_session = mongo.db.karaoke.find_one({"access_code": access_code})
            if existing_session:
                return jsonify({
                    "success": False,
                    "error": "Access code already exists"
                }), 400

            new_session = create_karaoke_session(title, password, access_code=access_code, mongo_db=mongo.db)
            # Insert the new session into the database
            result = mongo.db.karaoke.insert_one(new_session)

        return jsonify({
            "success": True,
            "data": {
                "id": str(result.inserted_id),
                "title": title,
                "access_code": new_session["access_code"],
                "created_at": new_session["created_at"].isoformat(),
                "expires_at": new_session["expires_at"].isoformat(),
                "items": []
            },
            "message": "Session created successfully"
        }), 201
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
                not check_password_hash(session["admin_password_hash"], password):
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