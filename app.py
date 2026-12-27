import logging
import os

from dotenv import load_dotenv

load_dotenv()  # must run before the routes import: they read API keys at import time

if not os.getenv("MONGO_URI"):
    raise SystemExit("ERROR: MONGO_URI is not set. The app can't start without its database.")
if not os.getenv("API_KEY_1"):
    logging.error("API_KEY_1 is not set. The app will run, but YouTube searches and new links will fail.")

from flask import Flask
from flask_cors import CORS
from pymongo.errors import ConnectionFailure, PyMongoError

from utilities.db import init_db
from routes.karaoke_item_routes import karaoke_item_bp
from routes.karaoke_routes import karaoke_bp

app = Flask(__name__)

# The sites whose pages may call this API, separated by commas
allowed_origins = os.getenv("ALLOWED_ORIGINS") or "http://localhost:5173,http://127.0.0.1:5173"
CORS(app, origins=[origin.strip().rstrip("/") for origin in allowed_origins.split(",") if origin.strip()])

mongo = init_db(app)
if mongo.db is None:
    raise SystemExit("ERROR: MONGO_URI has no database name. Put it after the host: "
                     "mongodb+srv://USER:PASS@HOST/karaoke_app")

# Register the karaoke routes
app.register_blueprint(karaoke_bp, url_prefix='/api')
app.register_blueprint(karaoke_item_bp, url_prefix='/api')

@app.route("/")
def home():
    """Home route to check if the app is running."""
    return "Karaoke App is running!"

@app.route("/health")
def health():
    """For Railway's health check. Leaves the database out on purpose: Railway restarts the
    app when this fails, and a restart can't fix a database outage."""
    return {"status": "ok"}

# Database initialization commands
@app.cli.command("init_db")
def init_db_command():
    """Initialize the database."""
    try:
        # Test the connection
        mongo.cx.admin.command('ping')
        print("Connected to MongoDB successfully!")

        # Create karaoke collection with indexes
        mongo.db.karaoke.create_index("created_at")
        mongo.db.karaoke.create_index("title")
        mongo.db.karaoke.create_index("access_code", unique=True)

        # Create TTL index for automatic expiration after 24 hours
        mongo.db.karaoke.create_index("expires_at", expireAfterSeconds=0)
        mongo.db.youtube_cache.create_index("expires_at", expireAfterSeconds=0)
        mongo.db.songs.create_index("expires_at", expireAfterSeconds=0)
    except PyMongoError as e:
        raise SystemExit("ERROR: Can't set up MongoDB. Check MONGO_URI, the database user, and that "
                         f"Atlas allows access from anywhere. {type(e).__name__}: {str(e)[:300]}")


@app.cli.command("test_connection")
def test_connection():
    """Test MongoDB connection."""
    try:
        mongo.cx.admin.command('ping')
        print("MongoDB connection successful!")
        # List available databases
        dbs = mongo.cx.list_database_names()
        print(f"Available databases: {dbs}")
    except ConnectionFailure as e:
        print(f"MongoDB connection failed: {e}")


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 5000)), debug=os.getenv("FLASK_DEBUG") == "1")