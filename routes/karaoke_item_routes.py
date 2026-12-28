from flask import Blueprint, request, jsonify

from utilities.answers import Fail, report_errors
from utilities.models import create_karaoke_item, guest_id, is_valid_new_id, live_session, public_item, \
    public_items, public_session, sent_text
from utilities.db import get_mongo
from utilities.security import admin_required, rate_limit, too_many_requests
from utilities.stage import cancel, change_session, find_item, item_or_fail, load_session, play, remove, undo_remove
from utilities.youtube import TooManySearches, extract_video_id, get_video, public_video, search_video, \
    search_videos, suggest_songs, video_url

# Create blueprint for karaoke item routes
karaoke_item_bp = Blueprint('karaoke_items', __name__)
report_errors(karaoke_item_bp)


@karaoke_item_bp.errorhandler(TooManySearches)
def too_many_searches(e):
    return too_many_requests(e.wait, "too_many_searches", "Too many song searches from this network. "
                                                          "Pasting a YouTube link still works.")


def queue_changed(session, data=None, message=None):
    """The new queue comes along, so the page doesn't have to ask for it"""
    return jsonify({
        "success": True,
        **({"data": data} if data else {}),
        "session": public_session(session),
        "message": message
    })


def item_added(session, item):
    return queue_changed(session, public_item(item), "Item added successfully"), 201


def video_id_or_fail(link):
    video_id = extract_video_id(link)
    if not video_id:
        raise Fail("link_invalid", "That doesn't look like a link to a YouTube video")
    return video_id


def video_or_fail(link, **options):
    video = get_video(video_id_or_fail(link), **options)
    if not video:
        raise Fail("video_not_found", "That YouTube video doesn't exist or is private", 404)
    return video


@karaoke_item_bp.route("/songs/suggestions", methods=["GET"])
@rate_limit("suggestions", 600, 60)
def get_suggestions():
    """Suggest known songs while a guest types. Never contacts YouTube."""
    return jsonify({
        "success": True,
        "data": suggest_songs(request.args.get("q", "")[:200])
    })


@karaoke_item_bp.route("/sessions/<session_id>/search", methods=["GET"])
@rate_limit("search", 120, 60)  # loose: real YouTube searches have their own limit
def search(session_id):
    """Find karaoke videos on YouTube to choose from. Only for people in a session."""
    load_session(session_id)
    title = request.args.get("q", "").strip()
    if not title:
        raise Fail("title_required", "A song title is required")
    if len(title) > 200:
        raise Fail("title_too_long", "Title must be 200 characters or less")
    return jsonify({
        "success": True,
        "data": [public_video(video) for video in search_videos(title)]
    })


@karaoke_item_bp.route("/sessions/<session_id>/video", methods=["GET"])
@rate_limit("video", 120, 60)
def look_at_link(session_id):
    """Show which video a pasted link leads to, before it is added"""
    load_session(session_id)
    return jsonify({
        "success": True,
        "data": public_video(video_or_fail(request.args.get("url", ""), adding=False))
    })


@karaoke_item_bp.route("/sessions/<session_id>/items", methods=["GET"])
def get_items(session_id):
    """Get all items for a karaoke session"""
    session = load_session(session_id)
    items = public_items(session)
    return jsonify({
        "success": True,
        "data": {
            "session_id": str(session["_id"]),
            "session_title": session["title"],
            "items": items,
            "count": len(items)
        }
    })


@karaoke_item_bp.route("/sessions/<session_id>/items", methods=["POST"])
@rate_limit("add-song", 120, 60)  # loose: real YouTube searches have their own limit
def add_item(session_id):
    """Add a new karaoke item to a session"""
    data = request.get_json()

    # Validate required fields
    username = sent_text(data, "username")
    link = sent_text(data, "video_url")
    title = sent_text(data, "title")
    artist = sent_text(data, "artist")

    if not username:
        raise Fail("name_required", "Username and a song title or YouTube link are required")

    if not title and not link:
        raise Fail("song_required", "Username and a song title or YouTube link are required")

    item_id = data.get("id")
    if not is_valid_new_id(item_id):
        raise Fail("invalid_id", "Invalid item ID format")

    if len(username) > 50:
        raise Fail("name_too_long", "Username must be 50 characters or less")

    if len(title) > 200:
        raise Fail("title_too_long", "Title must be 200 characters or less")

    if len(artist) > 200:
        raise Fail("title_too_long", "Artist must be 200 characters or less")

    session = load_session(session_id)

    # An earlier try of this same request got through, but its answer got lost
    if item_id and (earlier := find_item(session, item_id)):
        return item_added(session, earlier)

    if link:
        # Suggestions, search results and links all arrive this way, and never cost a search
        video = video_or_fail(link)
    else:
        video = search_video(title, artist)
        if not video:
            raise Fail("video_not_found", "No video found for that title and artist", 404)

    new_item = create_karaoke_item(username, video["video_url"], video["title"], item_id=item_id,
                                   guest_id=guest_id())

    # Does nothing if two tries of the same request came at the same moment and the other was first
    get_mongo().db.karaoke.update_one(
        {**live_session(session_id), "items.id": {"$ne": new_item["id"]}},
        {"$push": {"items": new_item}}
    )
    session = change_session(session_id, lambda _: None)
    return item_added(session, find_item(session, new_item["id"]) or new_item)


@karaoke_item_bp.route("/sessions/<session_id>/items/<item_id>", methods=["GET"])
def get_item(session_id, item_id):
    """Get a specific karaoke item"""
    return jsonify({
        "success": True,
        "data": public_item(item_or_fail(load_session(session_id), item_id))
    })


@karaoke_item_bp.route("/sessions/<session_id>/items/<item_id>", methods=["PUT"])
@admin_required
def update_item(session_id, item_id):
    """Update a karaoke item"""
    data = request.get_json()
    fields = {}

    if "username" in data:
        fields["username"] = sent_text(data, "username")
        if not fields["username"]:
            raise Fail("name_required", "Username cannot be empty")
        if len(fields["username"]) > 50:
            raise Fail("name_too_long", "Username must be 50 characters or less")

    if "video_url" in data:
        fields["video_url"] = video_url(video_id_or_fail(sent_text(data, "video_url")))

    if "title" in data:
        fields["title"] = sent_text(data, "title")
        if not fields["title"]:
            raise Fail("title_required", "Title cannot be empty")
        if len(fields["title"]) > 200:
            raise Fail("title_too_long", "Title must be 200 characters or less")

    if "is_completed" in data:
        fields["is_completed"] = bool(data["is_completed"])

    if not fields:
        raise Fail("bad_request", "No valid fields to update")

    session = change_session(session_id, lambda s: item_or_fail(s, item_id).update(fields))
    return queue_changed(session, public_item(find_item(session, item_id)), "Item updated successfully")


@karaoke_item_bp.route("/sessions/<session_id>/items/<item_id>", methods=["DELETE"])
@admin_required
def delete_item(session_id, item_id):
    """Delete a karaoke item from a session"""
    return queue_changed(remove(session_id, item_id), message="Item deleted successfully")


@karaoke_item_bp.route("/sessions/<session_id>/items/<item_id>/undo-remove", methods=["POST"])
@admin_required
def undo_delete_item(session_id, item_id):
    return queue_changed(undo_remove(session_id, item_id))


@karaoke_item_bp.route("/sessions/<session_id>/items/<item_id>/now-singing", methods=["PUT"])
@admin_required
def play_item(session_id, item_id):
    """Play: this song becomes the one being sung in 5 seconds"""
    return queue_changed(play(session_id, item_id))


@karaoke_item_bp.route("/sessions/<session_id>/items/<item_id>/now-singing", methods=["DELETE"])
@admin_required
def cancel_play_item(session_id, item_id):
    """Cancel during those 5 seconds"""
    return queue_changed(cancel(session_id, item_id))


@karaoke_item_bp.route("/sessions/<session_id>/items/<item_id>/toggle", methods=["PATCH"])
@admin_required
def toggle_item_completion(session_id, item_id):
    """Toggle completion status of a karaoke item"""
    def toggle(session):
        item = item_or_fail(session, item_id)
        item["is_completed"] = not item["is_completed"]

    completed = find_item(change_session(session_id, toggle), item_id)["is_completed"]
    return jsonify({
        "success": True,
        "data": {
            "item_id": item_id,
            "is_completed": completed
        },
        "message": f"Item marked as {'completed' if completed else 'pending'}"
    })


@karaoke_item_bp.route("/sessions/<session_id>/reorder", methods=["POST"])
@admin_required
def reorder_session_route(session_id):
    """Reorder items in a karaoke session based on fairness rules"""
    session = change_session(session_id, lambda _: None)
    items = public_items(session)
    return jsonify({
        "success": True,
        "data": {
            "session_id": str(session["_id"]),
            "items": items,
            "count": len(items)
        },
        "message": "Items reordered successfully"
    })
