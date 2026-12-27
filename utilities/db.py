from flask_pymongo import PyMongo
import os

mongo = PyMongo()

def init_db(app):
    """Initialize the database with the Flask app"""

    default_uri = 'mongodb://host.docker.internal:27017/karaoke_app'
    # setdefault: the tests set their own URI and wipe that database, so never override it
    app.config.setdefault('MONGO_URI', os.getenv('MONGO_URI', default_uri))

    # Initialize PyMongo with the app
    mongo.init_app(app, tz_aware=True)

    return mongo

def get_mongo():
    """Get the mongo instance"""
    return mongo