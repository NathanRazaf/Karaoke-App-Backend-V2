"""How the API reports errors. Pages turn the code into text in their own language; the English
"error" text is for people reading it and for the website from before the codes existed."""
import logging

from flask import jsonify
from pymongo.errors import PyMongoError
from werkzeug.exceptions import HTTPException

logger = logging.getLogger(__name__)


class Fail(Exception):
    """Stop and answer with this error"""
    def __init__(self, code, message, status=400):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def fail(code, message, status=400, **values):
    return jsonify({"success": False, "code": code, "error": message, **values}), status


def report_errors(blueprint):
    """Answer every error of these routes in the same shape, without technical details"""
    @blueprint.errorhandler(Fail)
    def known(e):
        return fail(e.code, e.message, e.status)

    @blueprint.errorhandler(PyMongoError)
    def database(e):
        logger.exception("Database error")
        return fail("server_error", "The database isn't responding. Please try again.", 500)

    @blueprint.errorhandler(HTTPException)
    def http(e):
        return fail("bad_request", e.name, e.code)

    @blueprint.errorhandler(Exception)
    def unexpected(e):
        logger.exception("Unexpected error")
        return fail("server_error", "Something went wrong. Please try again.", 500)
