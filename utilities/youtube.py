"""YouTube lookups. Only www.googleapis.com is ever contacted, never a URL that a user typed."""
import html
import logging
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import requests

from utilities.api_key_manager import APIKeyManager
from utilities.db import get_mongo
from utilities.security import hit

SEARCH_CACHE_LIFETIME = timedelta(days=7)
SONG_LIFETIME = timedelta(days=30)  # YouTube's terms: refresh or delete stored data after 30 days
MAX_SUGGESTIONS = 5
YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"}

api_key_manager = APIKeyManager()
logger = logging.getLogger(__name__)


class YouTubeUnavailable(Exception):
    """YouTube couldn't answer. The message is safe to show to users."""


class QuotaExhausted(YouTubeUnavailable):
    """No API calls of this kind are left, usually until midnight Pacific Time"""


class TooManySearches(Exception):
    """This address has used up its share of real searches for now"""
    def __init__(self, wait):
        super().__init__(wait)
        self.wait = wait


def _is_quota_error(response):
    if response.status_code == 429:
        return True
    try:
        errors = response.json()["error"]["errors"]
        return response.status_code == 403 and any(
            e.get("reason") in ("quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded") for e in errors)
    except (ValueError, KeyError, TypeError):
        return False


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
        if _is_quota_error(response):
            logger.warning("YouTube %s quota exhausted", endpoint)
            raise QuotaExhausted("YouTube's daily limit has been reached. Please try again tomorrow.")
        response.raise_for_status()
        return response.json().get("items", [])
    except (requests.RequestException, ValueError) as e:
        # Not the exception text: it can contain the request URL, and with it the API key
        status = getattr(getattr(e, "response", None), "status_code", None)
        logger.warning("YouTube %s failed: %s, status %s", endpoint, type(e).__name__, status)
        raise YouTubeUnavailable("YouTube isn't responding right now. Please try again.") from None


def _search_words(text):
    """Lower-case words without accents or punctuation, so "beyonce" finds "Beyoncé" """
    text = unicodedata.normalize("NFKD", text.casefold())
    text = "".join(c for c in text if not unicodedata.combining(c) and c not in "'\u2019")
    return re.findall(r"\w+", text)


def _remember_song(video_id, video):
    """Keep a public video for suggestions. Nothing about who added it, or where, is stored."""
    get_mongo().db.songs.replace_one({"_id": video_id}, {
        **video,
        "search": " ".join(_search_words(video["title"])),
        "expires_at": datetime.now(timezone.utc) + SONG_LIFETIME
    }, upsert=True)


def suggest_songs(text):
    """Songs we already know whose title contains every word of the text (the last may be unfinished)"""
    words = _search_words(text)[:10]
    if len("".join(words)) < 2:
        return []
    # ponytail: scans the whole collection; use a search index if it grows past ~100k songs
    return list(get_mongo().db.songs.find(
        {"$and": [{"search": {"$regex": f"(^| ){word}"}} for word in words]},
        {"_id": 0, "title": 1, "video_url": 1}
    ).limit(MAX_SUGGESTIONS))


def get_video(video_id):
    """Look up one video. Returns {"title", "video_url"}, or None if it doesn't exist or is private."""
    known = get_mongo().db.songs.find_one({"_id": video_id})
    if known:
        return {"title": known["title"], "video_url": known["video_url"]}

    items = _call("videos", part="snippet,status", id=video_id)
    if not items:
        return None
    video = {"title": items[0]["snippet"]["title"], "video_url": video_url(video_id)}
    if items[0]["status"]["privacyStatus"] == "public":  # an unlisted video isn't ours to suggest
        _remember_song(video_id, video)
    return video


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

    # Everyone at a party shares one address: this must let 30 guests search at the same moment
    wait = hit("search-burst", 40, 120) or hit("search-hour", 60, 3600)
    if wait:
        raise TooManySearches(wait)
    try:
        items = _call("search", part="snippet", q=query, type="video", maxResults=1)
    except QuotaExhausted:
        # Searches have their own small daily quota, so links still work
        raise QuotaExhausted("Song search has reached its daily limit. "
                             "You can still add any song by pasting its YouTube link instead.") from None
    except YouTubeUnavailable:
        raise YouTubeUnavailable("Song search isn't working right now. "
                                 "Try again, or paste the song's YouTube link instead.") from None
    if not items:
        return None
    video = {
        "title": html.unescape(items[0]["snippet"]["title"]),  # search results come HTML-escaped
        "video_url": video_url(items[0]["id"]["videoId"])
    }
    cache.replace_one({"_id": query.casefold()}, {
        **video, "expires_at": datetime.now(timezone.utc) + SEARCH_CACHE_LIFETIME
    }, upsert=True)
    _remember_song(items[0]["id"]["videoId"], video)
    return video
