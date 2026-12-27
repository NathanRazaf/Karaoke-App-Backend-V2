from datetime import datetime, timedelta, timezone

import requests
from flask import Blueprint, request, jsonify
from bson import ObjectId
from pymongo.errors import PyMongoError

from utilities.api_key_manager import APIKeyManager
from utilities.models import create_karaoke_item, live_session
import re
from utilities.db import get_mongo
from utilities.orderer import reorder_items
from utilities.security import admin_required, rate_limit

SEARCH_CACHE_LIFETIME = timedelta(days=7)

api_key_manager = APIKeyManager()
# Create blueprint for karaoke item routes
karaoke_item_bp = Blueprint('karaoke_items', __name__)


def validate_youtube_url(url):
    """Validate if URL is a valid YouTube URL"""
    youtube_patterns = [
        r'https?://(?:www\.)?youtube\.com/watch\?v=[\w-]+',
        r'https?://(?:www\.)?youtu\.be/[\w-]+',
        r'https?://(?:www\.)?youtube\.com/embed/[\w-]+',
    ]
    return any(re.match(pattern, url) for pattern in youtube_patterns)

def extract_video_id(url):
    """
    Extract video ID from a YouTube URL.
    Supports common formats like 'https://www.youtube.com/watch?v=abc123' or 'https://youtu.be/abc123'.
    Returns the video ID as a string or None if invalid.
    """
    patterns = [
        r'(?:v=|\/)([0-9A-Za-z_-]{11}).*',  # Standard watch URL
        r'youtu\.be\/([0-9A-Za-z_-]{11})',   # Shortened URL
        r'embed\/([0-9A-Za-z_-]{11})'        # Embed URL
    ]
    for pattern in patterns:
        match = re.search(pattern, url)
        if match:
            return match.group(1)
    return None

def get_video_details(video_id):
    """
    Fetch video details (title) from YouTube API for a given video ID.
    Returns a dict {'title': 'Video Title'} or None on failure/no results.
    """
    if not video_id:
        return None
    url = "https://www.googleapis.com/youtube/v3/videos"
    params = {
        "part": "snippet",
        "id": video_id,
        "key": api_key_manager.get_key()
    }
    try:
        response = requests.get(url, params=params, timeout=5)
        response.raise_for_status()
        data = response.json()
        if data.get("items") and len(data["items"]) > 0:
            return {"title": data["items"][0]["snippet"]["title"]}
        return None
    except (requests.RequestException, ValueError):
        return None  # Handle API errors, network issues, or invalid JSON

def search_youtube_video(title, artist=""):
    """
    Search for a YouTube karaoke video using the title and optional artist.
    Returns a tuple (video_url, video_title) for the first result, or None if no results or errors.
    Results are cached for a week, because each real search uses up scarce daily quota.
    """
    query = " ".join(f"{title} {artist} karaoke".split())
    cache = get_mongo().db.youtube_cache
    cached = cache.find_one({"_id": query.casefold()})
    if cached:
        return cached["video_url"], cached["title"]

    url = "https://www.googleapis.com/youtube/v3/search"
    params = {
        "part": "snippet",
        "q": query,
        "type": "video",
        "maxResults": 1,
        "key": api_key_manager.get_key()
    }
    try:
        response = requests.get(url, params=params, timeout=5)
        response.raise_for_status()
        data = response.json()
        if data.get("items") and len(data["items"]) > 0:
            item = data["items"][0]
            video_id = item["id"]["videoId"]
            video_title = item["snippet"]["title"]
            video_url = f"https://www.youtube.com/watch?v={video_id}"
            cache.replace_one({"_id": query.casefold()}, {
                "video_url": video_url,
                "title": video_title,
                "expires_at": datetime.now(timezone.utc) + SEARCH_CACHE_LIFETIME
            }, upsert=True)
            return video_url, video_title
        return None
    except (requests.RequestException, ValueError):
        return None  # Handle API errors, network issues, or invalid JSON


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
@rate_limit("add-song-minute", 15, 60)
@rate_limit("add-song-hour", 60, 3600)  # guests at one party often share an IP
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
        video_url = data.get("video_url", "").strip()
        title = data.get("title", "").strip()
        artist = data.get("artist", "").strip()

        if not all([username, title]):
            return jsonify({
                "success": False,
                "error": "Username and title are required"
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

        # New logic: Process video_url and title with API integration
        final_video_url = video_url

        if final_video_url:
            # If URL is provided, validate and fetch title
            if validate_youtube_url(final_video_url):
                video_id = extract_video_id(final_video_url)
                if video_id:
                    video_details = get_video_details(video_id)
                    if video_details:
                        final_title = video_details["title"]  # Override title
                    else:
                        # Fallback to search if details fetch fails
                        search_result = search_youtube_video(title, artist)
                        if search_result:
                            final_video_url, final_title = search_result
                        else:
                            return jsonify({
                                "success": False,
                                "error": "No valid video found for the given URL, title, and artist"
                            }), 404
                else:
                    # Invalid video ID, fallback to search
                    search_result = search_youtube_video(title, artist)
                    if search_result:
                        final_video_url, final_title = search_result
                    else:
                        return jsonify({
                            "success": False,
                            "error": "No valid video found for the given URL, title, and artist"
                        }), 404
            else:
                # Invalid URL, fallback to search
                search_result = search_youtube_video(title, artist)
                if search_result:
                    final_video_url, final_title = search_result
                else:
                    return jsonify({
                        "success": False,
                        "error": "No valid video found for the given URL, title, and artist"
                    }), 404
        else:
            # No URL provided, perform search
            search_result = search_youtube_video(title, artist)
            if search_result:
                final_video_url, final_title = search_result
            else:
                return jsonify({
                    "success": False,
                    "error": "No valid video found for the given title and artist"
                }), 404

        # Final validation: Ensure we have a valid URL after processing
        if not validate_youtube_url(final_video_url):
            return jsonify({
                "success": False,
                "error": "Unable to obtain a valid YouTube URL"
            }), 400

        mongo = get_mongo()

        # Check if session exists
        session = mongo.db.karaoke.find_one(live_session(session_id))
        if not session:
            return jsonify({
                "success": False,
                "error": "Session not found"
            }), 404

        # Create item with final values
        new_item = create_karaoke_item(username, final_video_url, final_title)

        result = mongo.db.karaoke.update_one(
            live_session(session_id),
            {"$push": {"items": new_item}}
        )

        if result.modified_count == 0:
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
        return jsonify({
            "success": True,
            "data": new_item,
            "message": "Item added successfully"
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
            video_url = data["video_url"].strip()
            if not video_url:
                return jsonify({
                    "success": False,
                    "error": "Video URL cannot be empty"
                }), 400
            if not validate_youtube_url(video_url):
                return jsonify({
                    "success": False,
                    "error": "Please provide a valid YouTube URL"
                }), 400
            update_fields["items.$.video_url"] = video_url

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

        if result.modified_count == 0:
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

        # Update the session with reordered items
        result = mongo.db.karaoke.update_one(
            live_session(session_id),
            {"$set": {"items": reordered_items}}
        )

        if result.modified_count == 0 and items != reordered_items:
            return jsonify({
                "success": False,
                "error": "Failed to update session with reordered items"
            }), 500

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
