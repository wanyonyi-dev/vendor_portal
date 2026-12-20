from flask import Blueprint

bp = Blueprint("vendor", __name__, url_prefix="/vendor")

from . import routes  # noqa: E402,F401
