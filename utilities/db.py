from flask_pymongo import PyMongo
import os

mongo = PyMongo()

def init_db(app):
    """Initialize the database with the Flask app"""

    default_uri = 'mongodb://host.docker.internal:27017/karaoke_app'
    app.config['MONGO_URI'] = os.getenv('MONGO_URI', default_uri)

    # Initialize PyMongo with the app
    mongo.init_app(app)

    return mongo

def get_mongo():
    """Get the mongo instance"""
    return mongo