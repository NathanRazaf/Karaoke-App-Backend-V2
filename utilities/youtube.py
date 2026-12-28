"""YouTube lookups. Only www.googleapis.com is ever contacted, never a URL that a user typed."""
import html
import logging
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import requests

from utilities.answers import Fail
from utilities.api_key_manager import APIKeyManager
from utilities.db import get_mongo
from utilities.security import hit

SEARCH_CACHE_LIFETIME = timedelta(days=7)
SONG_LIFETIME = timedelta(days=30)  # YouTube's terms: refresh or delete stored data after 30 days
MAX_SUGGESTIONS = 5
MAX_RESULTS = 5
YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"}

api_key_manager = APIKeyManager()
logger = logging.getLogger(__name__)


class YouTubeUnavailable(Fail):
    """YouTube couldn't answer. The message is safe to show to users."""
    def __init__(self, message, code="youtube_unavailable"):
        super().__init__(code, message, 503)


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
            raise QuotaExhausted("YouTube's daily limit has been reached. Please try again tomorrow.", "link_quota")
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


def _seconds(duration):
    """YouTube's "PT1H2M3S" as seconds, or None if it has no length (a live stream)"""
    parts = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", duration or "")
    if not parts:
        return None
    days, hours, minutes, seconds = (int(part or 0) for part in parts.groups())
    return ((days * 24 + hours) * 60 + minutes) * 60 + seconds or None


def _now():
    return datetime.now(timezone.utc)


def _remember_song(video, fetched_at):
    """Keep a public video for suggestions. Nothing about who added it, or where, is stored."""
    get_mongo().db.songs.replace_one({"_id": video["id"]}, {
        "title": video["title"],
        "video_url": video["video_url"],
        "duration": video.get("duration"),
        "search": " ".join(_search_words(video["title"])),
        "expires_at": fetched_at + SONG_LIFETIME
    }, upsert=True)


def _cache(key, videos, expires_at=None):
    get_mongo().db.youtube_cache.replace_one({"_id": key}, {
        # The first video on its own as well, for the version of this app that knew only one
        "title": videos[0]["title"], "video_url": videos[0]["video_url"],
        "videos": videos,
        "expires_at": expires_at or _now() + SEARCH_CACHE_LIFETIME
    }, upsert=True)


def _cached(**query):
    return get_mongo().db.youtube_cache.find_one({**query, "expires_at": {"$gt": _now()}})


def suggest_songs(text):
    """Songs we already know whose title contains every word of the text (the last may be unfinished)"""
    words = _search_words(text)[:10]
    if len("".join(words)) < 2:
        return []
    # ponytail: scans the whole collection; use a search index if it grows past ~100k songs
    return list(get_mongo().db.songs.find(
        {"$and": [{"search": {"$regex": f"(^| ){word}"}} for word in words]},
        {"_id": 0, "title": 1, "video_url": 1, "duration": 1}
    ).limit(MAX_SUGGESTIONS))


def get_video(video_id, adding=True):
    """Look up one video, or None if it doesn't exist or is private. This is where every added song
    gets its title, so a page can't make one up. Suggestions, search results and links that were
    looked at before are known already and cost nothing."""
    known = get_mongo().db.songs.find_one({"_id": video_id})
    if known:
        return {"id": video_id, "title": known["title"], "video_url": known["video_url"],
                "duration": known.get("duration")}

    fetched_at = _now()
    # ponytail: scans the cache; index videos.id if it grows past ~100k entries
    if cached := _cached(**{"videos.id": video_id}):
        video = next(v for v in cached["videos"] if v["id"] == video_id)
        fetched_at = cached["expires_at"] - SEARCH_CACHE_LIFETIME
    else:
        items = _call("videos", part="snippet,status,contentDetails", id=video_id)
        if not items:
            return None
        video = {
            "id": video_id,
            "title": items[0]["snippet"]["title"],
            "video_url": video_url(video_id),
            "channel": items[0]["snippet"].get("channelTitle"),
            "duration": _seconds(items[0].get("contentDetails", {}).get("duration")),
            "unlisted": items[0]["status"]["privacyStatus"] != "public"
        }
        _cache(f"video:{video_id}", [video])
    if adding and not video.get("unlisted"):  # an unlisted video isn't ours to suggest
        _remember_song(video, fetched_at)
    return video


def _query(title, artist=""):
    return " ".join(f"{title} {artist} karaoke".split())


def _search(query):
    """Up to 5 videos for one search.list call, kept for a week because these calls are scarce"""
    # Everyone at a party shares one address: this must let 30 guests search at the same moment
    wait = hit("search-burst", 40, 120) or hit("search-hour", 60, 3600)
    if wait:
        raise TooManySearches(wait)
    try:
        items = _call("search", part="snippet", q=query, type="video", maxResults=MAX_RESULTS)
    except QuotaExhausted:
        # Searches have their own small daily quota, so links still work
        raise QuotaExhausted("Song search has reached its daily limit. "
                             "You can still add any song by pasting its YouTube link instead.",
                             "search_quota") from None
    except YouTubeUnavailable:
        raise YouTubeUnavailable("Song search isn't working right now. "
                                 "Try again, or paste the song's YouTube link instead.") from None
    videos = [{
        "id": item["id"]["videoId"],
        "title": html.unescape(item["snippet"]["title"]),  # search results come HTML-escaped
        "video_url": video_url(item["id"]["videoId"]),
        "channel": html.unescape(item["snippet"].get("channelTitle", ""))
    } for item in items]
    if videos:
        _cache(query.casefold(), videos)
    return videos


def search_videos(title):
    """Karaoke videos to choose from, with their durations"""
    query = _query(title)
    cached = _cached(_id=query.casefold()) or {}
    videos = cached.get("videos") or _search(query)
    if videos and "duration" not in videos[0]:
        try:
            found = {item["id"]: item["contentDetails"]["duration"]
                     for item in _call("videos", part="contentDetails", id=",".join(v["id"] for v in videos))}
        except YouTubeUnavailable:
            return videos  # better without durations than not at all
        videos = [{**video, "duration": _seconds(found.get(video["id"]))} for video in videos]
        _cache(query.casefold(), videos, cached.get("expires_at"))
    return videos


def search_video(title, artist=""):
    """The first karaoke video for this title, or None. The website from before the list of results
    adds songs this way."""
    query = _query(title, artist)
    if cached := _cached(_id=query.casefold()):
        return {"title": cached["title"], "video_url": cached["video_url"]}
    videos = _search(query)
    if not videos:
        return None
    _remember_song(videos[0], _now())
    return videos[0]


def public_video(video):
    return {field: video.get(field) for field in ("title", "video_url", "channel", "duration")}
