from flask import flash, jsonify, redirect, request, url_for
from flask_wtf.csrf import CSRFError


def register(app):
    @app.errorhandler(CSRFError)
    def csrf_error(e):
        if request.headers.get("X-Requested-With") == "fetch":
            return jsonify(error="Your session expired. Reload the page."), 400
        flash("Your session expired. Please try again.", "error")
        return redirect(request.referrer or url_for("main.dashboard"))
