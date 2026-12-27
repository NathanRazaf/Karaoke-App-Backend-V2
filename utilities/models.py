# MongoDB JSON Schema for validation
from datetime import datetime, timedelta, timezone
import random
import string
from bson import ObjectId
from werkzeug.security import generate_password_hash

MAX_PASSWORD_LENGTH = 50

KARAOKE_SCHEMA = {
    "$jsonSchema": {
        "bsonType": "object",
        "required": ["title", "created_at", "items", "access_code", "expires_at"],
        "properties": {
            "title": {
                "bsonType": "string",
                "minLength": 1, 
                "maxLength": 100,
                "description": "Title of the karaoke session"
            },
            "admin_password_hash": {
                "bsonType": "string",
                "description": "Salted hash of the admin password"
            },
            "created_at": {
                "bsonType": "date",
                "description": "Creation timestamp"
            },
            "expires_at": {
                "bsonType": "date",
                "description": "Expiration timestamp (24 hours after creation)"
            },
            "access_code": {
                "bsonType": "string",
                "minLength": 6,
                "maxLength": 6,
                "description": "6-character unique access code"
            },
            "items": {
                "bsonType": "array",
                "description": "Array of karaoke items",
                "items": {
                    "bsonType": "object",
                    "required": ["id", "username", "video_url", "title", "is_completed"],
                    "properties": {
                        "id": {
                            "bsonType": "string",
                            "description": "Unique identifier for the item"
                        },
                        "username": {
                            "bsonType": "string",
                            "minLength": 1,
                            "maxLength": 50,
                            "description": "Username of the person"
                        },
                        "video_url": {
                            "bsonType": "string",
                            "pattern": "^https?://.*youtube.*",
                            "description": "YouTube video URL"
                        },
                        "title": {
                            "bsonType": "string",
                            "minLength": 1,
                            "maxLength": 200,
                            "description": "Title of the song"
                        },
                        "is_completed": {
                            "bsonType": "bool",
                            "description": "Whether the item is completed"
                        }
                    }
                }
            }
        }
    }
}


def generate_access_code(mongo_db, max_attempts=100):
    """Generate a unique 6-character access code with only numbers"""
    characters = string.digits

    for _ in range(max_attempts):
        # Generate a 6-character code
        code = ''.join(random.choices(characters, k=6))

        # Check if code already exists
        existing = mongo_db.karaoke.find_one({"access_code": code})
        if not existing:
            return code

    # If we couldn't generate a unique code after max_attempts, raise an error
    raise ValueError("Unable to generate unique access code after maximum attempts")


def create_karaoke_item(username, video_url, title, is_completed=False):
    """Helper function to create a karaoke item"""
    return {
        "id": str(ObjectId()),
        "username": username,
        "video_url": video_url,
        "title": title,
        "is_completed": is_completed
    }


def live_session(session_id):
    """Query for a session that hasn't expired (MongoDB can take a minute to delete expired ones)"""
    return {"_id": ObjectId(session_id), "expires_at": {"$gt": datetime.now(timezone.utc)}}


def public_session(session):
    """The only session fields that may leave the server (never the password hash or tokens)"""
    return {
        "_id": str(session["_id"]),
        "title": session["title"],
        "access_code": session["access_code"],
        "created_at": session["created_at"].isoformat(),
        "expires_at": session["expires_at"].isoformat(),
        "items": session.get("items", [])
    }


def create_karaoke_session(title, admin_password, access_code=None, items=None, mongo_db=None):
    """Helper function to create a karaoke session"""
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(hours=24)

    if not access_code:
        # Generate unique access code if mongo_db is provided
        if mongo_db is not None:
            access_code = generate_access_code(mongo_db)
        else:
            # Fallback for cases where mongo_db is not available (like tests)
            # Generate a random code without uniqueness check
            characters = string.ascii_uppercase + string.digits
            access_code = ''.join(random.choices(characters, k=6))

    return {
        "title": title,
        "admin_password_hash": generate_password_hash(admin_password),
        "created_at": now,
        "expires_at": expires_at,
        "access_code": access_code,
        "items": items or []
    }