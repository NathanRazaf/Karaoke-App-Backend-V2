"""YouTube lookups. Only www.googleapis.com is ever contacted, never a URL that a user typed."""
import html
import logging
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import requests

from utilities.api_key_manager import APIKeyManager
from utilities.db import get_mongo

SEARCH_CACHE_LIFETIME = timedelta(days=7)
YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"}

api_key_manager = APIKeyManager()
logger = logging.getLogger(__name__)


class YouTubeUnavailable(Exception):
    """YouTube couldn't answer. The message is safe to show to users."""


def extract_video_id(url):
    """Return the video ID of a YouTube link, or None if it isn't one"""
    url = url.strip()
    if not re.match(r"https?://", url, re.IGNORECASE):
        url = "https://" + url
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
    except ValueError:
        return None

    path = [segment for segment in parts.path.split("/") if segment]
    video_id = None
    if host == "youtu.be" and path:
        video_id = path[0]
    elif host in YOUTUBE_HOSTS and path == ["watch"]:
        video_id = parse_qs(parts.query).get("v", [""])[0]
    elif host in YOUTUBE_HOSTS and len(path) >= 2 and path[0] in ("shorts", "live", "embed"):
        video_id = path[1]
    return video_id if re.fullmatch(r"[0-9A-Za-z_-]{11}", video_id or "") else None


def video_url(video_id):
    return f"https://www.youtube.com/watch?v={video_id}"


def _call(endpoint, **params):
    """Call the YouTube API and return the list of items"""
    try:
        response = requests.get(
            f"https://www.googleapis.com/youtube/v3/{endpoint}",
            params={**params, "key": api_key_manager.get_key()},
            timeout=5
        )
        response.raise_for_status()
        return response.json().get("items", [])
    except (requests.RequestException, ValueError) as e:
        # Not the exception text: it can contain the request URL, and with it the API key
        status = getattr(getattr(e, "response", None), "status_code", None)
        logger.warning("YouTube %s failed: %s, status %s", endpoint, type(e).__name__, status)
        raise YouTubeUnavailable("YouTube isn't responding right now. Please try again.") from None


def get_video(video_id):
    """Look up one video. Returns {"title", "video_url"}, or None if it doesn't exist or is private."""
    items = _call("videos", part="snippet", id=video_id)
    if not items:
        return None
    return {"title": items[0]["snippet"]["title"], "video_url": video_url(video_id)}


def search_video(title, artist=""):
    """
    Find a karaoke video. Returns {"title", "video_url"}, or None if nothing matches.
    Results are cached for a week, because each real search uses up scarce daily quota.
    """
    query = " ".join(f"{title} {artist} karaoke".split())
    cache = get_mongo().db.youtube_cache
    cached = cache.find_one({"_id": query.casefold()})
    if cached:
        return {"title": cached["title"], "video_url": cached["video_url"]}

    items = _call("search", part="snippet", q=query, type="video", maxResults=1)
    if not items:
        return None
    video = {
        "title": html.unescape(items[0]["snippet"]["title"]),  # search results come HTML-escaped
        "video_url": video_url(items[0]["id"]["videoId"])
    }
    cache.replace_one({"_id": query.casefold()}, {
        **video, "expires_at": datetime.now(timezone.utc) + SEARCH_CACHE_LIFETIME
    }, upsert=True)
    return video
