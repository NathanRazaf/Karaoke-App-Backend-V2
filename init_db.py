"""
Creates the database indexes. Run before starting the app; safe to repeat.
Doesn't load Flask, because every second of startup counts ten times on Render's free CPU.
"""
import os

from dotenv import load_dotenv
from pymongo import MongoClient
from pymongo.errors import PyMongoError


def mongo_uri():
    """The database address from the settings, or a clear error"""
    uri = os.getenv("MONGO_URI")
    if not uri:
        raise SystemExit("ERROR: MONGO_URI is not set. The app can't start without its database.")
    host_and_name = uri.split("://", 1)[-1].rpartition("@")[2].split("?")[0]
    if not host_and_name.partition("/")[2]:
        raise SystemExit("ERROR: MONGO_URI has no database name. Put it after the host: "
                         "mongodb+srv://USER:PASS@HOST/karaoke_app")
    return uri


def create_indexes(db):
    db.karaoke.create_index("created_at")
    db.karaoke.create_index("title")
    db.karaoke.create_index("access_code", unique=True)
    # MongoDB deletes documents once they expire
    for collection in (db.karaoke, db.youtube_cache, db.songs):
        collection.create_index("expires_at", expireAfterSeconds=0)


if __name__ == "__main__":
    load_dotenv()
    try:
        with MongoClient(mongo_uri()) as client:
            create_indexes(client.get_default_database())
    except PyMongoError as e:
        raise SystemExit("ERROR: Can't set up MongoDB. Check MONGO_URI, the database user, and that "
                         f"Atlas allows access from anywhere. {type(e).__name__}: {str(e)[:300]}")
    print("Database is ready.")
