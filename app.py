import logging
import os

from dotenv import load_dotenv

load_dotenv()  # must run before the routes import: they read API keys at import time

if not os.getenv("API_KEY_1"):
    logging.error("API_KEY_1 is not set. The app will run, but YouTube searches and new links will fail.")

from flask import Flask
from flask_cors import CORS
from pymongo.errors import ConnectionFailure

from init_db import mongo_uri
from utilities.db import init_db
from routes.karaoke_item_routes import karaoke_item_bp
from routes.karaoke_routes import karaoke_bp

app = Flask(__name__)

# The sites whose pages may call this API, separated by commas
allowed_origins = os.getenv("ALLOWED_ORIGINS") or "http://localhost:5173,http://127.0.0.1:5173"
# max_age: browsers ask permission before requests with a guest ID; once in a while is enough, not every time
CORS(app, origins=[origin.strip().rstrip("/") for origin in allowed_origins.split(",") if origin.strip()],
     max_age=7200)

app.config["MONGO_URI"] = mongo_uri()
mongo = init_db(app)

# Register the karaoke routes
app.register_blueprint(karaoke_bp, url_prefix='/api')
app.register_blueprint(karaoke_item_bp, url_prefix='/api')

@app.route("/")
def home():
    """Home route to check if the app is running."""
    return "Karaoke App is running!"

@app.route("/health")
def health():
    """For Render's health check, and for pages to wake a sleeping server early. Leaves the
    database out on purpose: Render restarts the app when this fails, and a restart can't fix
    a database outage."""
    return {"status": "ok"}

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