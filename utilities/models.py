# MongoDB JSON Schema for validation
from datetime import datetime, timedelta, timezone
import secrets
from bson import ObjectId
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

MAX_PASSWORD_LENGTH = 50

# OWASP's minimum for Argon2id. It takes far less CPU than scrypt or PBKDF2 of the same strength,
# which matters on a tenth of a CPU. Don't lower these.
password_hasher = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1)


def is_admin_password(session, password):
    try:
        return password_hasher.verify(session["admin_password_hash"], password)
    except (VerificationError, InvalidHashError):
        return False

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


def is_valid_new_id(value):
    """Pages may choose the ID of what they create, so that a repeated request can be recognised"""
    return value is None or (isinstance(value, str) and ObjectId.is_valid(value))


def is_guessable(code):
    """Codes that someone guessing would try first: 111111, 121212, 123123, 123456, 654321..."""
    return len(set(code)) <= 2 or code[:3] == code[3:] or code in "01234567890" or code in "09876543210"


def generate_access_code(mongo_db, max_attempts=100):
    """Generate a unique 6-digit access code"""
    for _ in range(max_attempts):
        code = f"{secrets.randbelow(10 ** 6):06d}"
        if not is_guessable(code) and not mongo_db.karaoke.find_one({"access_code": code}):
            return code

    # If we couldn't generate a unique code after max_attempts, raise an error
    raise ValueError("Unable to generate unique access code after maximum attempts")


def create_karaoke_item(username, video_url, title, is_completed=False, item_id=None):
    """Helper function to create a karaoke item"""
    return {
        "id": item_id or str(ObjectId()),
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


def create_karaoke_session(title, admin_password, mongo_db, access_code=None, items=None, session_id=None):
    """Helper function to create a karaoke session"""
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(hours=24)

    if not access_code:
        access_code = generate_access_code(mongo_db)

    return {
        "_id": ObjectId(session_id),  # a new one if there is none
        "title": title,
        "admin_password_hash": password_hasher.hash(admin_password),
        "created_at": now,
        "expires_at": expires_at,
        "access_code": access_code,
        "items": items or []
    }