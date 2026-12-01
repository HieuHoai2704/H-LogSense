"""Jinja presentation helpers shared by page and API responses."""

from flask import render_template, url_for

from app.i18n import translate
from app.services.incidents import STATUS_LABELS


def say(message):
    """Translate a (template, arguments) message; arguments may be messages themselves."""
    text, values = message
    return translate(text, *[say(v) if isinstance(v, tuple) else v for v in values])


def plural(count, one, other, *values):
    """The singular message for exactly one, else the plural; both are catalog entries of their own."""
    return translate(one if count == 1 else other, *(values or (count,)))


def context(view):
    def filter_url(**changes):
        state = dict(view["state"])
        if not set(changes) <= {
            "selection_start",
            "selection_end",
            "selection_detector",
            "page",
            "mode",
            "sort",
            "row_page",
            "timezone",
        }:
            state.update(selection_start="", selection_end="", selection_detector="")
        if "page" not in changes:
            state["page"] = 1
        state.update(changes)
        return url_for("dashboard", **state)

    chips = []
    for key in ["host", "service", "severity", "detector"]:
        for value in view["state"][key]:
            label = next(f["label"] for f in view["facets"][key] if f["value"] == value)
            chips.append(
                dict(
                    label=f"{key.title()}: {label}",
                    url=filter_url(**{key: [v for v in view["state"][key] if v != value]}),
                )
            )
    for value in view["state"].get("incident_status", []):
        chips.append(
            dict(
                label=f"{translate('Status')}: {translate(STATUS_LABELS[value])}",
                url=filter_url(incident_status=[v for v in view["state"]["incident_status"] if v != value]),
            )
        )
    if view["state"]["q"]:
        chips.append(dict(label=f"Search: {view['state']['q']}", url=filter_url(q="")))
    return dict(
        view=view, filter_url=filter_url, chips=chips, say=say, plural=plural, status_labels=STATUS_LABELS
    )


RENDERED_ONLY = {
    "incidents",
    "chart",
    "peak",
}  # shown through the HTML; datetimes and tuples stay server-side


def payload(view):
    html = render_template("partials/workspace.html", **context(view))
    return {key: value for key, value in view.items() if key not in RENDERED_ONLY} | {"html": html}
