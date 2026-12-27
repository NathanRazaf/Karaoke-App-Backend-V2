from flask_pymongo import PyMongo

mongo = PyMongo()

def init_db(app):
    """Connect to the database in app.config["MONGO_URI"]"""
    # Initialize PyMongo with the app
    mongo.init_app(app, tz_aware=True)

    return mongo

def get_mongo():
    """Get the mongo instance"""
    return mongo