import os

from dotenv import load_dotenv

load_dotenv()  # must run before the routes import: they read API keys at import time

from flask import Flask
from flask_cors import CORS
from pymongo.errors import ConnectionFailure

from utilities.db import init_db
from routes.karaoke_item_routes import karaoke_item_bp
from routes.karaoke_routes import karaoke_bp

app = Flask(__name__)

CORS(app)

mongo = init_db(app)

# Register the karaoke routes
app.register_blueprint(karaoke_bp, url_prefix='/api')
app.register_blueprint(karaoke_item_bp, url_prefix='/api')

@app.route("/")
def home():
    """Home route to check if the app is running."""
    return "Karaoke App is running!"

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
    except ConnectionFailure:
        print("Failed to connect to MongoDB. Make sure MongoDB is running.")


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