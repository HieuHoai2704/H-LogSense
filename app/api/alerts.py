"""Scoped incidents with append-only application audit history and role checks."""

from flask import Blueprint, g, jsonify, request
from sqlalchemy import select

from app.domain import Alert, AlertAudit, AlertRule, User, UserDataset
from app.extensions import db
from app.i18n import translate
from app.models import Detector
from app.security import require_dataset, roles
from app.services.investigation import QueryError, integer
from app.services.redaction import redact

alerts_api = Blueprint("alerts", __name__)


@alerts_api.errorhandler(QueryError)
def invalid(error):
    return jsonify(error={"code": "invalid_query", "message": translate(str(error))}), 400


@alerts_api.post("/api/v1/alert-rules")
@roles("staff", "admin")
def create_rule():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        raise QueryError("JSON object required.")
    dataset = integer(data.get("dataset_id"), 1, 2**63 - 1, "Dataset")
    require_dataset(dataset)
    name = data.get("name")
    priority = data.get("min_priority", "High")
    host = data.get("host")
    detector = data.get("detector_id")
    if (
        not isinstance(name, str)
        or not 1 <= len(name) <= 100
        or not isinstance(priority, str)
        or priority not in {"Low", "Medium", "High", "Critical"}
    ):
        raise QueryError("Valid name and priority required.")
    if host is not None and (not isinstance(host, str) or len(host) > 128):
        raise QueryError("Invalid host.")
    if detector is not None:
        detector = integer(detector, 1, 2**63 - 1, "Detector")
        if db.session.get(Detector, detector) is None:
            raise QueryError("Detector not found.")
    rule = AlertRule(
        dataset_id=dataset,
        name=name,
        min_priority=priority,
        host=host,
        detector_id=detector,
        cooldown_seconds=integer(data.get("cooldown_seconds", 300), 0, 86400, "Cooldown"),
    )
    db.session.add(rule)
    db.session.commit()
    return jsonify(rule_id=rule.id), 201


@alerts_api.get("/api/v1/alerts")
@roles("staff", "admin")
def list_alerts():
    dataset = integer(request.args.get("dataset_id"), 1, 2**63 - 1, "Dataset")
    require_dataset(dataset)
    before = integer(request.args.get("before_id", 2**63 - 1), 1, 2**63 - 1, "Cursor")
    limit = integer(request.args.get("limit", 50), 1, 100, "Page size")
    rows = list(
        db.session.scalars(
            select(Alert)
            .where(Alert.dataset_id == dataset, Alert.id < before)
            .order_by(Alert.id.desc())
            .limit(limit + 1)
        )
    )
    return jsonify(
        items=[
            dict(
                id=a.id,
                anomaly_id=a.anomaly_id,
                run_id=a.run_id,
                status=a.status,
                assigned_to=a.assigned_to,
                evidence_url=f"/api/v1/database/anomalies/{a.anomaly_id}/evidence?dataset_id={dataset}",
            )
            for a in rows[:limit]
        ],
        next_before_id=rows[limit - 1].id if len(rows) > limit else None,
    )


@alerts_api.route("/api/v1/alerts/<int:alert_id>", methods=["GET", "PATCH"])
@roles("staff", "admin")
def alert_detail(alert_id):
    alert = db.session.scalar(select(Alert).where(Alert.id == alert_id).with_for_update())
    if alert is None:
        return jsonify(error={"code": "not_found"}), 404
    require_dataset(alert.dataset_id)
    if request.method == "PATCH":
        data = request.get_json(silent=True) or {}
        if not isinstance(data, dict):
            raise QueryError("JSON object required.")
        if set(data) - {"status", "assigned_to", "note"}:
            raise QueryError("Unknown incident change.")
        changes = {}
        if "status" in data:
            target = data["status"]
            if not isinstance(target, str):
                raise QueryError("Unknown incident change.")
            allowed = {
                "open": {"acknowledged"},
                "acknowledged": {"investigating", "resolved"},
                "investigating": {"acknowledged", "resolved"},
                "resolved": {"open"},
            }
            if target != alert.status and (target not in allowed[alert.status]):
                return jsonify(error={"code": "invalid_transition"}), 409
            changes["status"] = {"old": alert.status, "new": target}
            alert.status = target
            if target == "acknowledged":
                alert.acknowledged_by = g.user.id
        if "assigned_to" in data:
            user_id = integer(data["assigned_to"], 1, 2**63 - 1, "Assignee")
            user = db.session.get(User, user_id)
            granted = db.session.scalar(
                select(UserDataset.id).where(
                    UserDataset.user_id == user_id,
                    UserDataset.dataset_id == alert.dataset_id,
                )
            )
            if not user or not user.active or not granted:
                raise QueryError("Assignee must have dataset permission and an investigation role.")
            changes["assigned_to"] = {"old": alert.assigned_to, "new": user_id}
            alert.assigned_to = user_id
        if "note" in data:
            if not isinstance(data["note"], str) or not 1 <= len(data["note"]) <= 2000:
                raise QueryError("Note must be 1..2000 characters.")
            changes["note"] = redact(data["note"])
        if changes:
            db.session.add(
                AlertAudit(
                    dataset_id=alert.dataset_id,
                    alert_id=alert.id,
                    actor_id=g.user.id,
                    action="updated",
                    details=changes,
                )
            )
        db.session.commit()
    history = list(
        db.session.scalars(
            select(AlertAudit)
            .where(
                AlertAudit.dataset_id == alert.dataset_id,
                AlertAudit.alert_id == alert.id,
            )
            .order_by(AlertAudit.id.desc())
            .limit(100)
        )
    )
    return jsonify(
        id=alert.id,
        status=alert.status,
        assigned_to=alert.assigned_to,
        acknowledged_by=alert.acknowledged_by,
        anomaly_id=alert.anomaly_id,
        run_id=alert.run_id,
        history=[
            dict(
                id=h.id,
                actor_id=h.actor_id,
                action=h.action,
                details=h.details,
                timestamp=h.timestamp.isoformat(),
            )
            for h in history
        ],
        history_limit=100,
        evidence_url=f"/api/v1/database/anomalies/{alert.anomaly_id}/evidence?dataset_id={alert.dataset_id}",
    )


MAX_TRIAGE = 5000


@alerts_api.post("/api/v1/incidents/triage")
@roles("staff", "admin")
def triage_incident():
    """Set the status of an incident, take it (assign it to yourself) or release it, and add a note.

    The incident is sent as the ids of its anomalies; each gets the same triage row, so the state
    survives when another time range or filter groups the anomalies differently."""
    from datetime import datetime, timezone

    from app.domain import TRIAGE_STATUSES, AnomalyNote, AnomalyTriage
    from app.models import AnomalyOutput

    data = request.get_json(silent=True)
    if not isinstance(data, dict) or set(data) - {"dataset_id", "anomaly_ids", "status", "assign", "note"}:
        raise QueryError("Unknown triage fields.")
    dataset = integer(data.get("dataset_id"), 1, 2**63 - 1, "Dataset")
    require_dataset(dataset)
    ids = data.get("anomaly_ids")
    if (
        not isinstance(ids, list)
        or not 1 <= len(ids) <= MAX_TRIAGE
        or not all(type(i) is int and i > 0 for i in ids)
    ):
        raise QueryError("Choose the anomalies of one incident.")
    status, assign, note = data.get("status"), data.get("assign"), data.get("note")
    if status is not None and status not in TRIAGE_STATUSES:
        raise QueryError("Unknown incident status.")
    if assign not in (None, "me", "nobody"):
        raise QueryError("Assign to yourself or to nobody.")
    if note is not None and (not isinstance(note, str) or not note.strip() or len(note) > 1000):
        raise QueryError("A note is 1 to 1000 characters.")
    ids = sorted(set(ids))
    known = set(
        db.session.scalars(
            select(AnomalyOutput.id).where(AnomalyOutput.dataset_id == dataset, AnomalyOutput.id.in_(ids))
        )
    )
    if known != set(ids):
        raise QueryError("Some anomalies are not in this dataset.")
    moment = datetime.now(timezone.utc)
    existing = {
        row.anomaly_id: row
        for row in db.session.scalars(
            select(AnomalyTriage)
            .where(AnomalyTriage.dataset_id == dataset, AnomalyTriage.anomaly_id.in_(ids))
            .with_for_update()
        )
    }
    if status is not None or assign is not None:
        for anomaly_id in ids:
            row = existing.get(anomaly_id)
            if row is None:
                row = AnomalyTriage(dataset_id=dataset, anomaly_id=anomaly_id, status="new")
                db.session.add(row)
            if status is not None:
                row.status = status
            if assign == "me":
                row.assignee_id = g.user.id
                if status is None and row.status == "new":
                    row.status = "open"  # taking an incident starts work on it
            elif assign == "nobody":
                row.assignee_id = None
            row.updated_by, row.updated_at = g.user.id, moment
    if note is not None:
        db.session.add(
            AnomalyNote(dataset_id=dataset, anomaly_id=ids[0], author_id=g.user.id, body=redact(note.strip()))
        )
    db.session.commit()
    return jsonify(status="saved", anomalies=len(ids))
