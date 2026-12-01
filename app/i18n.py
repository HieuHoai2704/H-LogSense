"""Local interface catalogs and a browser language preference."""

from functools import lru_cache
import json
from pathlib import Path
import re
from typing import Any, cast
from urllib.parse import urlsplit

from flask import (
    Blueprint,
    Flask,
    Response,
    abort,
    current_app,
    has_request_context,
    redirect,
    request,
    url_for,
)
from werkzeug.wrappers import Response as WerkzeugResponse

LANGUAGES = {
    "en": "English",
    "vi": "Tiếng Việt",
    "es": "Español",
    "fr": "Français",
    "de": "Deutsch",
    "it": "Italiano",
    "pt": "Português",
    "nl": "Nederlands",
    "ru": "Русский",
    "ja": "日本語",
    "ko": "한국어",
    "zh-Hans": "简体中文",
    "id": "Bahasa Indonesia",
    "th": "ไทย",
    "tr": "Türkçe",
}
COOKIE = "logsense_language"
locale_pages = Blueprint("locale_pages", __name__)


def current_language() -> str:
    if not has_request_context():
        return "en"
    default = current_app.config.get("DEFAULT_INTERFACE_LANGUAGE", "en")
    language = request.cookies.get(COOKIE, default)
    return language if language in LANGUAGES else default


@lru_cache(maxsize=len(LANGUAGES))
def catalog(language: str) -> dict[str, Any]:
    """English message -> translation. A value is a string, or a dict of CLDR plural categories
    ("one", "few", "many", "other") for messages the browser formats with a count (see i18n.js)."""
    if language == "en":
        return {}
    path = Path(__file__).with_name("locales") / f"{language}.json"
    return cast(dict[str, Any], json.loads(path.read_text(encoding="utf-8")))


def translate(message: str, *values: object) -> str:
    result = catalog(current_language()).get(message, message)
    if not isinstance(result, str):  # plural forms are chosen in the browser
        result = result.get("other", message)
    if not values:
        return result
    return re.sub(
        r"\{(\d+)\}",
        lambda match: str(values[int(match[1])]) if int(match[1]) < len(values) else match[0],
        result,
    )


@locale_pages.post("/preferences/language")
def select_language() -> WerkzeugResponse:
    # Only this site may change the preference (the form posts same-origin; no token needed).
    site = request.headers.get("Sec-Fetch-Site")
    origin = request.headers.get("Origin")
    if site not in (None, "same-origin", "none") or (origin and origin != request.host_url.rstrip("/")):
        abort(403)
    language = request.form.get("language", "")
    if language not in LANGUAGES:
        abort(400)
    target = request.form.get("next", "")
    if (
        not target.startswith("/")
        or target.startswith("//")
        or "\\" in target
        or any(ord(char) < 32 or ord(char) == 127 for char in target)
    ):
        target = url_for("dashboard", workspace="logs")
    else:
        try:
            parsed = urlsplit(target)
        except ValueError:
            parsed = None
        if parsed is None or parsed.scheme or parsed.netloc:
            target = url_for("dashboard", workspace="logs")
    response = redirect(target, code=303)
    response.set_cookie(
        COOKIE,
        language,
        max_age=365 * 24 * 60 * 60,
        secure=bool(current_app.config["SESSION_COOKIE_SECURE"]),
        httponly=True,
        samesite="Lax",
    )
    response.headers["Cache-Control"] = "no-store"
    return response


# Thousands separator per interface language: 13.576 in Vietnamese, 13,576 in English.
DOT_GROUPING = {"de", "es", "id", "it", "nl", "pt", "tr", "vi"}
SPACE_GROUPING = {"fr", "ru"}


def format_number(value: object, language: str | None = None) -> str:
    """An integer with the interface language's thousands separator; anything else unchanged."""
    if not isinstance(value, int) or isinstance(value, bool):
        return str(value)
    text = f"{value:,}"
    language = language or current_language()
    if language in DOT_GROUPING:
        return text.replace(",", ".")
    if language in SPACE_GROUPING:
        return text.replace(",", "\u202f")
    return text


def format_decimal(value: object, places: int = 2, language: str | None = None) -> str:
    """A number with the interface language's decimal mark: 99,8 in Vietnamese, 99.8 in English."""
    if not isinstance(value, int | float) or isinstance(value, bool):
        return str(value)
    text = f"{float(value):,.{places}f}"  # a fixed number of places, so a column of figures lines up
    language = language or current_language()
    if language in DOT_GROUPING:
        return text.replace(",", "\u00a0").replace(".", ",")
    if language in SPACE_GROUPING:
        return text.replace(",", "\u202f").replace(".", ",")
    return text


def initialize_i18n(app: Flask) -> None:
    app.register_blueprint(locale_pages)

    @app.context_processor
    def interface_language() -> dict[str, object]:
        language = current_language()
        return {
            "tr": translate,
            "interface_language": language,
            "languages": LANGUAGES,
            "interface_catalog": catalog(language),
            "format_number": lambda value: format_number(value, language),
            "decimal": lambda value, places=2: format_decimal(value, places, language),
        }

    @app.after_request
    def language_headers(response: Response) -> Response:
        if response.mimetype == "text/html" or request.endpoint == "anomalies.investigation":
            response.headers["Content-Language"] = current_language()
            response.vary.add("Cookie")
        return response
