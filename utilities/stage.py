"""Who sings now, who starts next, and saving changes to the queue.

A session stores the ID of the song being sung in now_singing. After Play, starting holds the next
song's ID and the moment it takes over. Nothing runs at that moment: whoever reads the session
next, a guest or a host, finds the time has passed and settles it. So it works with the host's
page closed."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone

from bson import ObjectId

from utilities.answers import Fail
from utilities.db import get_mongo
from utilities.models import live_session
from utilities.orderer import reorder_items

COUNTDOWN = timedelta(seconds=5)
MAX_REMOVED = 20  # songs kept for Undo
QUEUE = ("items", "now_singing", "starting")


def find_item(session, item_id):
    return next((item for item in session["items"] if item["id"] == item_id), None)


def item_or_fail(session, item_id):
    item = find_item(session, item_id)
    if not item:
        raise Fail("item_not_found", "Item not found", 404)
    return item


def _is_due(session):
    return bool(session.get("starting")) and session["starting"]["at"] <= datetime.now(timezone.utc)


def _settle(session):
    """Start the song whose countdown is over, and forget songs that were sung or removed meanwhile"""
    waiting = {item["id"] for item in session["items"] if not item["is_completed"]}
    singing, starting = session.get("now_singing"), session.get("starting")
    if starting and starting["id"] not in waiting:
        starting = None
    session["starting"] = starting
    if _is_due(session):
        if singing in waiting:
            find_item(session, singing)["is_completed"] = True
        singing, session["starting"] = starting["id"], None
    session["now_singing"] = singing if singing in waiting else None


def _read(session_id):
    if not ObjectId.is_valid(session_id):
        raise Fail("invalid_id", "Invalid session ID format")
    session = get_mongo().db.karaoke.find_one(live_session(session_id))
    if not session:
        raise Fail("session_not_found", "Session not found", 404)
    return session


def settled(session):
    return change_session(str(session["_id"]), lambda _: None) if _is_due(session) else session


def load_session(session_id):
    """The session as it is right now, or an error for the page"""
    return settled(_read(session_id))


def change_session(session_id, change, tries=50):
    """Read the session, let change() edit its queue, put it in order and save it. If someone else
    changed the queue in between, start over, so no change is ever lost or based on an old queue."""
    for _ in range(tries):
        session = _read(session_id)
        before = {field: deepcopy(session.get(field)) for field in QUEUE}
        _settle(session)
        change(session)
        _settle(session)  # the change may have removed the song that was singing or starting
        # The starting song isn't treated differently here, so Cancel finds the old order again
        session["items"] = reorder_items(session["items"], session["now_singing"])
        after = {field: session[field] for field in QUEUE}
        if after == before:
            return session
        saved = get_mongo().db.karaoke.update_one(
            {**live_session(session_id), **before},
            {"$set": {**after, "removed": session.get("removed", [])}}
        )
        if saved.matched_count:
            return session
    raise Fail("server_error", "The queue is very busy. Please try again.", 503)


def play(session_id, item_id):
    """Start the countdown for this song. Repeating it changes nothing, so a double click, a retry or a
    second host pressing Play for the same song starts it once."""
    def change(session):
        item = item_or_fail(session, item_id)
        if session["now_singing"] == item_id:
            return
        if item["is_completed"]:
            raise Fail("already_sung", "This song was already sung", 409)
        if session["starting"]:
            if session["starting"]["id"] != item_id:
                raise Fail("already_starting", "Another song is already starting", 409)
            return
        session["starting"] = {"id": item_id, "at": datetime.now(timezone.utc) + COUNTDOWN}
    return change_session(session_id, change)


def cancel(session_id, item_id):
    """Stop this song's countdown. Too late once it has started: then this changes nothing."""
    def change(session):
        if session["starting"] and session["starting"]["id"] == item_id:
            session["starting"] = None
    return change_session(session_id, change)


def remove(session_id, item_id):
    def change(session):
        item = item_or_fail(session, item_id)
        index = session["items"].index(item)
        del session["items"][index]
        session["removed"] = [*session.get("removed", []), {"item": item, "index": index}][-MAX_REMOVED:]
    return change_session(session_id, change)


def undo_remove(session_id, item_id):
    """Bring back a removed song, with its singer and its place"""
    def change(session):
        if find_item(session, item_id):
            return
        gone = next((r for r in session.get("removed", []) if r["item"]["id"] == item_id), None)
        if not gone:
            raise Fail("item_not_found", "Item not found", 404)
        session["removed"].remove(gone)
        session["items"].insert(gone["index"], gone["item"])
    return change_session(session_id, change)
