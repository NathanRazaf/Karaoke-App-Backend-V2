from flask import Blueprint, request, jsonify
from bson import ObjectId
from pymongo.errors import PyMongoError

from utilities.models import create_karaoke_item, is_valid_new_id, live_session
from utilities.db import get_mongo
from utilities.orderer import reorder_items
from utilities.security import admin_required, rate_limit, too_many_requests
from utilities.youtube import TooManySearches, YouTubeUnavailable, extract_video_id, get_video, \
    search_video, suggest_songs, video_url

# Create blueprint for karaoke item routes
karaoke_item_bp = Blueprint('karaoke_items', __name__)


def find_item(session, item_id):
    return next((item for item in session["items"] if item["id"] == item_id), None) if session else None


def item_added(item):
    return jsonify({
        "success": True,
        "data": item,
        "message": "Item added successfully"
    }), 201


@karaoke_item_bp.route("/songs/suggestions", methods=["GET"])
@rate_limit("suggestions", 600, 60)
def get_suggestions():
    """Suggest known songs while a guest types. Never contacts YouTube."""
    try:
        return jsonify({
            "success": True,
            "data": suggest_songs(request.args.get("q", "")[:200])
        })
    except PyMongoError as e:
        return jsonify({
            "success": False,
            "error": f"Database error: {str(e)}"
        }), 500


@karaoke_item_bp.route("/sessions/<session_id>/items", methods=["GET"])
def get_items(session_id):
    """Get all items for a karaoke session"""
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

        items = session.get("items", [])

        # Apply reordering logic to the items
        reordered_items = reorder_items(items)

        return jsonify({
            "success": True,
            "data": {
                "session_id": str(session["_id"]),
                "session_title": session["title"],
                "items": reordered_items,
                "count": len(reordered_items)
            }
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

@karaoke_item_bp.route("/sessions/<session_id>/items", methods=["POST"])
@rate_limit("add-song", 120, 60)  # loose: real YouTube searches have their own limit in search_video
def add_item(session_id):
    """Add a new karaoke item to a session"""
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

        # Validate required fields
        username = data.get("username", "").strip()
        item_id = data.get("id")
        if not is_valid_new_id(item_id):
            return jsonify({
                "success": False,
                "error": "Invalid item ID format"
            }), 400
        link = data.get("video_url", "").strip()
        title = data.get("title", "").strip()
        artist = data.get("artist", "").strip()

        if not username or not (title or link):
            return jsonify({
                "success": False,
                "error": "Username and a song title or YouTube link are required"
            }), 400

        # Validate field lengths (existing)
        if len(username) > 50:
            return jsonify({
                "success": False,
                "error": "Username must be 50 characters or less"
            }), 400

        if len(title) > 200:
            return jsonify({
                "success": False,
                "error": "Title must be 200 characters or less"
            }), 400

        if len(artist) > 200:
            return jsonify({
                "success": False,
                "error": "Artist must be 200 characters or less"
            }), 400

        mongo = get_mongo()

        # Check if session exists
        session = mongo.db.karaoke.find_one(live_session(session_id))
        if not session:
            return jsonify({
                "success": False,
                "error": "Session not found"
            }), 404

        # An earlier try of this same request got through, but its answer got lost
        if earlier := find_item(session, item_id):
            return item_added(earlier)

        if link:
            # A link names the exact video, so it never costs a search
            video_id = extract_video_id(link)
            if not video_id:
                return jsonify({
                    "success": False,
                    "error": "That doesn't look like a link to a YouTube video"
                }), 400
            video = get_video(video_id)
            if not video:
                return jsonify({
                    "success": False,
                    "error": "That YouTube video doesn't exist or is private"
                }), 404
        else:
            video = search_video(title, artist)
            if not video:
                return jsonify({
                    "success": False,
                    "error": "No video found for that title and artist"
                }), 404

        new_item = create_karaoke_item(username, video["video_url"], video["title"], item_id=item_id)

        result = mongo.db.karaoke.update_one(
            {**live_session(session_id), "items.id": {"$ne": new_item["id"]}},
            {"$push": {"items": new_item}}
        )

        if result.modified_count == 0:
            # Two tries of the same request at the same moment: the other one was first
            if earlier := find_item(mongo.db.karaoke.find_one(live_session(session_id)), new_item["id"]):
                return item_added(earlier)
            return jsonify({
                "success": False,
                "error": "Failed to add item to session"
            }), 500

        # Reorder items after adding the new item
        result = reorder_session_items(session_id)
        if result.status_code != 200:
            return jsonify({
                "success": False,
                "error": "Failed to reorder items after adding new item"
            }), 500

        # Return with overridden values
        return item_added(new_item)
    except TooManySearches as e:
        return too_many_requests(e.wait, "Too many song searches from this network. "
                                         "Pasting a YouTube link still works.")
    except YouTubeUnavailable as e:
        return jsonify({
            "success": False,
            "error": str(e)
        }), 503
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


@karaoke_item_bp.route("/sessions/<session_id>/items/<item_id>", methods=["GET"])
def get_item(session_id, item_id):
    """Get a specific karaoke item"""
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

        # Find the item
        item = None
        for i in session.get("items", []):
            if i["id"] == item_id:
                item = i
                break

        if not item:
            return jsonify({
                "success": False,
                "error": "Item not found"
            }), 404

        return jsonify({
            "success": True,
            "data": item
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


@karaoke_item_bp.route("/sessions/<session_id>/items/<item_id>", methods=["PUT"])
@admin_required
def update_item(session_id, item_id):
    """Update a karaoke item"""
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

        mongo = get_mongo()
        session = mongo.db.karaoke.find_one(live_session(session_id))

        if not session:
            return jsonify({
                "success": False,
                "error": "Session not found"
            }), 404

        # Check if item exists
        item_exists = any(item["id"] == item_id for item in session.get("items", []))
        if not item_exists:
            return jsonify({
                "success": False,
                "error": "Item not found"
            }), 404

        # Validate and update fields
        update_fields = {}

        if "username" in data:
            username = data["username"].strip()
            if not username:
                return jsonify({
                    "success": False,
                    "error": "Username cannot be empty"
                }), 400
            if len(username) > 50:
                return jsonify({
                    "success": False,
                    "error": "Username must be 50 characters or less"
                }), 400
            update_fields["items.$.username"] = username

        if "video_url" in data:
            link = data["video_url"].strip()
            if not link:
                return jsonify({
                    "success": False,
                    "error": "Video URL cannot be empty"
                }), 400
            video_id = extract_video_id(link)
            if not video_id:
                return jsonify({
                    "success": False,
                    "error": "Please provide a valid YouTube URL"
                }), 400
            update_fields["items.$.video_url"] = video_url(video_id)

        if "title" in data:
            title = data["title"].strip()
            if not title:
                return jsonify({
                    "success": False,
                    "error": "Title cannot be empty"
                }), 400
            if len(title) > 200:
                return jsonify({
                    "success": False,
                    "error": "Title must be 200 characters or less"
                }), 400
            update_fields["items.$.title"] = title

        if "is_completed" in data:
            update_fields["items.$.is_completed"] = bool(data["is_completed"])

        if not update_fields:
            return jsonify({
                "success": False,
                "error": "No valid fields to update"
            }), 400

        result = mongo.db.karaoke.update_one(
            {**live_session(session_id), "items.id": item_id},
            {"$set": update_fields}
        )

        # Not modified_count: repeating an update that already worked is fine
        if result.matched_count == 0:
            return jsonify({
                "success": False,
                "error": "Failed to update item"
            }), 500

        # Reorder items after updating
        reorder_result = reorder_session_items(session_id)
        if reorder_result.status_code != 200:
            return jsonify({
                "success": False,
                "error": "Failed to reorder items after updating"
            }), 500

        # Get updated item
        updated_session = mongo.db.karaoke.find_one(live_session(session_id))
        updated_item = None
        for item in updated_session.get("items", []):
            if item["id"] == item_id:
                updated_item = item
                break

        return jsonify({
            "success": True,
            "data": updated_item,
            "message": "Item updated successfully"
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


@karaoke_item_bp.route("/sessions/<session_id>/items/<item_id>", methods=["DELETE"])
@admin_required
def delete_item(session_id, item_id):
    """Delete a karaoke item from a session"""
    try:
        if not ObjectId.is_valid(session_id):
            return jsonify({
                "success": False,
                "error": "Invalid session ID format"
            }), 400

        mongo = get_mongo()
        result = mongo.db.karaoke.update_one(
            live_session(session_id),
            {"$pull": {"items": {"id": item_id}}}
        )

        if result.matched_count == 0:
            return jsonify({
                "success": False,
                "error": "Session not found"
            }), 404

        if result.modified_count == 0:
            return jsonify({
                "success": False,
                "error": "Item not found"
            }), 404

        # Reorder items after deletion
        reorder_result = reorder_session_items(session_id)
        if reorder_result.status_code != 200:
            return jsonify({
                "success": False,
                "error": "Failed to reorder items after deletion"
            }), 500

        return jsonify({
            "success": True,
            "message": "Item deleted successfully"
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


@karaoke_item_bp.route("/sessions/<session_id>/items/<item_id>/toggle", methods=["PATCH"])
@admin_required
def toggle_item_completion(session_id, item_id):
    """Toggle completion status of a karaoke item"""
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

        # Find the current completion status
        current_status = None
        for item in session.get("items", []):
            if item["id"] == item_id:
                current_status = item["is_completed"]
                break

        if current_status is None:
            return jsonify({
                "success": False,
                "error": "Item not found"
            }), 404

        # Toggle the status
        new_status = not current_status
        result = mongo.db.karaoke.update_one(
            {**live_session(session_id), "items.id": item_id},
            {"$set": {"items.$.is_completed": new_status}}
        )

        if result.modified_count == 0:
            return jsonify({
                "success": False,
                "error": "Failed to toggle completion status"
            }), 500

        # Reorder items after toggling
        reorder_result = reorder_session_items(session_id)
        if reorder_result.status_code != 200:
            return jsonify({
                "success": False,
                "error": "Failed to reorder items after toggling completion status"
            }), 500

        return jsonify({
            "success": True,
            "data": {
                "item_id": item_id,
                "is_completed": new_status
            },
            "message": f"Item marked as {'completed' if new_status else 'pending'}"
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


@karaoke_item_bp.route("/sessions/<session_id>/reorder", methods=["POST"])
@admin_required
def reorder_session_route(session_id):
    return reorder_session_items(session_id)


def reorder_session_items(session_id):
    """Reorder items in a karaoke session based on fairness rules"""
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

        items = session.get("items", [])
        reordered_items = reorder_items(items)

        # Only write if the queue is still the one we read. Otherwise a song added in the meantime
        # would be lost, and whoever added it reorders the full queue anyway.
        mongo.db.karaoke.update_one(
            {**live_session(session_id), "items": items},
            {"$set": {"items": reordered_items}}
        )

        return jsonify({
            "success": True,
            "data": {
                "session_id": str(session["_id"]),
                "items": reordered_items,
                "count": len(reordered_items)
            },
            "message": "Items reordered successfully"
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
