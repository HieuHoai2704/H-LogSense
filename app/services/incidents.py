"""Incidents: anomalies that happen together, shown as one unit of work.

The grouping is a transparent rule, not a model, and every incident states why its anomalies were joined.
An anomaly joins an incident when either

* its time window overlaps or directly follows the incident (``start <= incident end``), on any host:
  many hosts failing in the same windows is one system-wide event; or
* it starts at most ``GAP`` after the incident's latest end and shares a host or a component with it.

An incident never spans more than ``MAX_SPAN``, so dense logs cannot chain into one endless incident.

Records come from either investigation source (fixtures or MySQL) in one shape: ``id``, ``start`` and
``end`` (aware datetimes), ``host``, ``service``, ``severity``, ``detector``, ``detector_id``, ``score``,
``evidence`` (a dict, possibly empty), ``statuses`` (the alert states of the anomaly) and ``message``.
Explanations are message templates with arguments, translated where they are rendered; they restate stored
evidence and never claim a root cause.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from app.demo import PRIORITIES

Record = dict[str, Any]
Message = tuple[str, tuple[object, ...]]

GAP = timedelta(minutes=10)
MAX_SPAN = timedelta(minutes=60)
MAX_RECORDS = 5000  # anomalies grouped per request; beyond this the view says it is truncated
SHOWN = 25  # incidents listed per request
STATUSES = ("new", "open", "resolved")
STATUS_LABELS = {"new": "New", "open": "In progress", "resolved": "Resolved"}
SHAPES = {4: "diamond", 3: "triangle", 2: "circle", 1: "dot"}
SYMBOLS = {4: "◆", 3: "▲", 2: "●", 1: "○"}
REASONS = {
    "time": "Overlapping or adjacent time windows",
    "host": "Same host, at most 10 minutes apart",
    "service": "Same component, at most 10 minutes apart",
}
REASON_ORDER = ("time", "host", "service")


def rank(severity: str | None) -> int:
    return PRIORITIES.get(severity or "", 0)


def status_of(statuses: list[str]) -> str:
    """New until an alert exists; in progress while any alert is unresolved; resolved when all are."""
    if not statuses:
        return "new"
    return "resolved" if all(s == "resolved" for s in statuses) else "open"


def group(records: list[Record], gap: timedelta = GAP, span: timedelta = MAX_SPAN) -> list[Record]:
    """Incidents in chronological order of their first anomaly."""
    incidents: list[Record] = []
    active: list[Record] = []
    for record in sorted(records, key=lambda r: (r["start"], r["id"])):
        active = [i for i in active if record["start"] <= i["end"] + gap]
        match: tuple[Record, str] | None = None
        for incident in active:
            if record["end"] - incident["start"] > span:
                continue
            if record["start"] <= incident["end"]:
                match = (incident, "time")
            elif record["host"] and record["host"] in incident["hosts"]:
                match = (incident, "host")
            elif record["service"] and record["service"] in incident["services"]:
                match = (incident, "service")
            if match:
                break
        if match is None:
            incident = dict(
                start=record["start"], end=record["end"], records=[], hosts=Counter(), services=Counter()
            )
            incident["reasons"] = set()
            incidents.append(incident)
            active.append(incident)
        else:
            incident, reason = match
            incident["reasons"].add(reason)
        incident["records"].append(record)
        incident["end"] = max(incident["end"], record["end"])
        if record["host"]:
            incident["hosts"][record["host"]] += 1
        if record["service"]:
            incident["services"][record["service"]] += 1
    return [finish(i) for i in incidents]


def lead(records: list[Record]) -> Record:
    """The anomaly that explains the incident: the most severe, then the largest observed count, then the first."""

    def key(r: Record) -> tuple[int, float, float]:
        observed = r["evidence"].get("observed_event_count")
        return (
            rank(r["severity"]),
            float(observed) if isinstance(observed, int | float) else 0.0,
            -r["start"].timestamp(),
        )

    return max(records, key=key)


def finish(incident: Record) -> Record:
    records = incident["records"]
    first = min(records, key=lambda r: (r["start"], r["id"]))
    main = lead(records)
    detectors = Counter(r["detector"] for r in records)
    statuses = [s for r in records for s in r["statuses"]]
    severity = max(records, key=lambda r: rank(r["severity"]))["severity"]
    # A person's triage outranks the alert-derived status: the latest update across the incident wins.
    triaged = [r["triage"] for r in records if r.get("triage")]
    latest = max(triaged, key=lambda t: t["updated_at"]) if triaged else None
    notes = sorted((n for r in records for n in r.get("notes", [])), key=lambda n: n["created_at"])
    return dict(
        id="INC-" + first["id"],
        start=incident["start"],
        end=incident["end"],
        severity=severity,
        rank=rank(severity),
        symbol=SYMBOLS.get(rank(severity), "·"),
        status=latest["status"] if latest else status_of(statuses),
        assignee=latest["assignee"] if latest else None,
        notes=notes,
        anomaly_ids=[r["anomaly_id"] for r in records if r.get("anomaly_id")],
        member_ids=[r["id"] for r in records],
        count=len(records),
        hosts=incident["hosts"].most_common(),
        services=incident["services"].most_common(),
        detectors=detectors.most_common(),
        reasons=[REASONS[r] for r in REASON_ORDER if r in incident["reasons"]] or ["Single anomaly"],
        lead=main,
        title=title(main, incident["hosts"]),
        why=explain(main),
        samples=[],
    )


def where(hosts: Counter[str]) -> Message:
    if len(hosts) > 1:
        return ("{0} hosts", (len(hosts),))
    return ("{0}", (next(iter(hosts), "unknown host"),))


def title(record: Record, hosts: Counter[str]) -> Message:
    evidence = record["evidence"]
    place = where(hosts)
    if evidence.get("model") == "window-lr":
        return ("Unusual log content on {0}", (place,))
    if "observed_event_count" in evidence and evidence.get("comparison") == ">":
        return ("Event surge on {0}", (place,))
    if "observed_event_count" in evidence:
        return ("Unusual log pattern on {0}", (place,))
    return ("{0} on {1}", (record["detector"], place))


def number(value: object) -> str:
    """A number in the interface language: 13.576 and 10,01 in Vietnamese, 13,576 and 10.01 in English."""
    from app.i18n import format_decimal, format_number

    if isinstance(value, bool) or not isinstance(value, int | float):
        return str(value)
    return format_number(int(value)) if float(value).is_integer() else format_decimal(value, 2)


def explain(record: Record) -> list[Message]:
    """Why the lead anomaly was flagged, restating only what its detector stored."""
    evidence = record["evidence"]
    observed = evidence.get("observed_event_count")
    threshold = evidence.get("threshold")
    reference = evidence.get("reference") if isinstance(evidence.get("reference"), dict) else {}
    minutes = record.get("window_minutes")
    host = record["host"] or "unknown host"
    lines: list[Message] = []
    if evidence.get("model") == "window-lr" and threshold is not None:
        lines.append(
            (
                "{0}: the Window LR model gives {1}% (score {2}, threshold {3}) for {4} events in the window.",
                (
                    host,
                    number(round(100 * float(evidence.get("probability", 0)), 1)),
                    number(record["score"]),
                    number(threshold),
                    number(observed or "?"),
                ),
            )
        )
        for text, count in evidence.get("top_templates", [])[:2]:
            lines.append(("Strongest log pattern: “{0}” ×{1}.", (text, number(count))))
    elif observed is not None and evidence.get("comparison") == ">" and threshold is not None:
        lines.append(
            (
                "{0} logged {1} events in {2} minutes; the threshold is {3}.",
                (host, number(observed), number(minutes or "?"), number(threshold)),
            )
        )
        if "mean_event_count" in reference:
            lines.append(("Training windows averaged {0} events.", (number(reference["mean_event_count"]),)))
    elif observed is not None and evidence.get("comparison") == "<" and threshold is not None:
        lines.append(
            (
                "{0}: Isolation Forest score {1} is below the threshold {2} ({3} events in the window).",
                (host, number(record["score"]), number(threshold), number(observed)),
            )
        )
        if record.get("more_unusual_than") is not None:
            lines.append(
                ("More unusual than {0}% of the windows scored in this run.", (record["more_unusual_than"],))
            )
    elif evidence.get("actual") and evidence.get("typical"):
        lines.append(("Observed {0}; typical {1}.", (evidence["actual"], evidence["typical"])))
    elif threshold is not None:
        lines.append(("Score {0}; the threshold is {1}.", (number(record["score"]), number(threshold))))
    else:
        lines.append(("{0} flagged this anomaly.", (record["detector"],)))
    return lines


def summarize(incidents: list[Record], wanted: list[str]) -> Record:
    """Status counts over every incident, then the requested statuses in triage order."""
    counts = Counter(i["status"] for i in incidents)
    chosen = [i for i in incidents if not wanted or i["status"] in wanted]
    chosen.sort(key=lambda i: (i["status"] == "resolved", -i["rank"], -i["end"].timestamp(), i["id"]))
    for number_, incident in enumerate(chosen, 1):
        incident["number"] = number_
    return dict(
        total=len(chosen),
        open=sum(1 for i in incidents if i["status"] != "resolved"),
        status_counts=[
            dict(value=s, label=STATUS_LABELS[s], count=counts[s], selected=s in wanted) for s in STATUSES
        ],
        shown=chosen[:SHOWN],
    )


def decorate(items: list[Record], start: datetime, end: datetime, zone: str) -> None:
    """Display labels and the links each listed incident offers, clipped to the query range."""
    from app.services.investigation import ZONES, iso

    local = ZoneInfo(ZONES[zone])
    for incident in items:
        a, b = incident["start"].astimezone(local), incident["end"].astimezone(local)
        same_day = a.date() == b.date()
        incident["time_label"] = a.strftime("%d/%m %H:%M") + (
            "" if a == b else "–" + (b.strftime("%H:%M") if same_day else b.strftime("%d/%m %H:%M"))
        )
        incident["start_iso"] = iso(incident["start"])
        lower = max(start, incident["start"])
        upper = min(end, max(incident["end"], incident["start"] + timedelta(seconds=1)))
        if upper <= lower:
            lower, upper = max(start, upper - timedelta(seconds=1)), upper
        incident["selection_start"], incident["selection_end"] = iso(lower), iso(upper)
        for note in incident.get("notes", []):
            note["time_label"] = note["created_at"].astimezone(local).strftime("%d/%m %H:%M")
        context = timedelta(minutes=5)
        incident["log_start"], incident["log_end"] = (
            iso(incident["start"] - context),
            iso(incident["end"] + context),
        )


def peak(cells: list[Record], records: list[Record]) -> Record | None:
    """The busiest timeline bin and the host with most anomalies in it."""
    best = max(cells, key=lambda c: c["count"], default=None)
    if best is None or not best["count"]:
        return None
    from app.services.investigation import instant

    a, b = instant(best["start"]), instant(best["end"])
    hosts = Counter(r["host"] for r in records if r["host"] and a <= r["start"] < b)
    return dict(cell=best, host=hosts.most_common(1)[0][0] if hosts else None)


def chart(
    cells: list[Record], incidents: list[Record], start: datetime, end: datetime, volume: list[int] | None
) -> Record:
    """Geometry for the anomaly line chart: points and markers in percent, incident bands, optional volume."""
    count = len(cells)
    top = max((c["count"] for c in cells), default=0)
    span = (end - start).total_seconds() or 1.0

    def x(index: int) -> float:
        return round((index + 0.5) / count * 100, 3) if count else 0.0

    def y(value: float, maximum: float) -> float:
        return round(value / maximum * 90, 3) if maximum else 0.0

    points = " ".join(f"{x(i) * 10:.1f},{100 - y(c['count'], top):.1f}" for i, c in enumerate(cells))
    bins = []
    for i, cell in enumerate(cells):
        level = cell["priority"]
        bins.append(
            dict(
                cell=cell, x=x(i), y=y(cell["count"], top), shape=SHAPES.get(level), symbol=SYMBOLS.get(level)
            )
        )
    bands = []
    for incident in incidents:
        left = max(0.0, (incident["start"] - start).total_seconds() / span * 100)
        right = min(100.0, (incident["end"] - start).total_seconds() / span * 100)
        bands.append(
            dict(number=incident["number"], left=round(left, 3), width=round(max(right - left, 0.8), 3))
        )
    trend = None
    if volume is not None and any(volume):
        most = max(volume)
        trend = dict(
            points=" ".join(f"{x(i) * 10:.1f},{100 - y(v, most):.1f}" for i, v in enumerate(volume)),
            maximum=most,
        )
    return dict(points=points, bins=bins, bands=bands, maximum=top, volume=trend)
