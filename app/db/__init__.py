"""MongoDB persistence layer using PyMongo AsyncMongoClient."""

from app.db.mongo import MongoStore

__all__ = ["MongoStore"]
