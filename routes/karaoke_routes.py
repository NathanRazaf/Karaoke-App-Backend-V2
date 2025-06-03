from flask import Blueprint, request, jsonify
from bson import ObjectId
from pymongo.errors import PyMongoError, DuplicateKeyError
from utilities.models import create_karaoke_session
from utilities.db import get_mongo

# Create blueprint for karaoke session routes
karaoke_bp = Blueprint('karaoke', __name__)


@karaoke_bp.route("/sessions", methods=["GET"])
def list_sessions():
    """Get all karaoke sessions"""
    try:
        mongo = get_mongo()
        sessions = list(mongo.db.karaoke.find().sort("created_at", -1))

        # Convert ObjectId to string for JSON serialization
        for session in sessions:
            session['_id'] = str(session['_id'])

        return jsonify({
            "success": True,
            "data": sessions,
            "count": len(sessions)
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
        session = mongo.db.karaoke.find_one({"_id": ObjectId(session_id)})

        if not session:
            return jsonify({
                "success": False,
                "error": "Session not found"
            }), 404

        session['_id'] = str(session['_id'])
        return jsonify({
            "success": True,
            "data": session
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
        session = mongo.db.karaoke.find_one({"access_code": access_code.upper()})

        if not session:
            return jsonify({
                "success": False,
                "error": "Session not found with this access code"
            }), 404

        session['_id'] = str(session['_id'])

        # Convert datetime objects to ISO format strings
        if 'created_at' in session and session['created_at']:
            session['created_at'] = session['created_at'].isoformat()
        if 'expires_at' in session and session['expires_at']:
            session['expires_at'] = session['expires_at'].isoformat()

        return jsonify({
            "success": True,
            "data": session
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


@karaoke_bp.route("/sessions/<session_id>", methods=["PUT"])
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
            {"_id": ObjectId(session_id)},
            {"$set": {"title": title}}
        )

        if result.matched_count == 0:
            return jsonify({
                "success": False,
                "error": "Session not found"
            }), 404

        # Get updated session
        updated_session = mongo.db.karaoke.find_one({"_id": ObjectId(session_id)})
        updated_session['_id'] = str(updated_session['_id'])

        return jsonify({
            "success": True,
            "data": updated_session,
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
def delete_session(session_id):
    """Delete a karaoke session"""
    try:
        if not ObjectId.is_valid(session_id):
            return jsonify({
                "success": False,
                "error": "Invalid session ID format"
            }), 400

        mongo = get_mongo()
        result = mongo.db.karaoke.delete_one({"_id": ObjectId(session_id)})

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