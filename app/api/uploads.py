"""Authenticated multipart uploads; HTTP validates/stages but never imports."""

from flask import Blueprint, g, jsonify, request
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.i18n import translate
from app.models import Dataset
from app.security import require_dataset, roles
from app.services.bgl_ingestion import ImportBusyError, import_lease
from app.services.uploads import (
    MAX_ATTEMPTS,
    MAX_REQUEST_BYTES,
    UploadError,
    discard,
    job_for_upload,
    load_bundle,
    queue_upload,
    serialize_job,
    stage_file,
)

uploads_api = Blueprint("uploads", __name__)


@uploads_api.errorhandler(UploadError)
def invalid(error):
    db.session.rollback()
    return jsonify(
        error={"code": error.code, "message": translate(error.message, *error.message_args)}
    ), error.status


@uploads_api.post("/api/v1/uploads")
@roles("staff", "admin")
def upload():
    # Override the request only. Login and unrelated endpoints keep their global
    # 1MiB cap. Set limits before accessing form/files in the multipart parser.
    request.max_content_length = MAX_REQUEST_BYTES
    request.max_form_memory_size = 256 * 1024
    request.max_form_parts = 8
    if request.mimetype != "multipart/form-data":
        raise UploadError("invalid_form", "Use multipart/form-data with one source file.", 400)
    from app.forms import UploadForm

    form = UploadForm()
    if not form.validate_on_submit():
        return jsonify(
            error={
                "code": "invalid_form",
                "message": "Valid fields, file and signed form CSRF token required.",
                "fields": form.errors,
            }
        ), 400
    if (
        set(request.form) - {"csrf_token", "dataset_id", "idempotency_key", "batch_key", "batch_total"}
        or set(request.files) != {"file"}
        or len(request.files.getlist("file")) != 1
        or any(len(request.form.getlist(key)) != 1 for key in request.form)
    ):
        raise UploadError("invalid_form", "Only one file and the supported fields are accepted.", 400)
    dataset_id = form.dataset_id.data
    require_dataset(dataset_id)
    if db.session.get(Dataset, dataset_id) is None:
        raise UploadError("dataset_unavailable", "Dataset unavailable.", 409)
    bundle = stage_file(form.file.data)
    accepted = False
    try:
        analysis = (
            {"batch": form.batch_key.data, "total": form.batch_total.data} if form.batch_key.data else None
        )
        job, created = queue_upload(
            db.session, g.user, dataset_id, form.idempotency_key.data, bundle, analysis
        )
        db.session.commit()
        accepted = created
        response = serialize_job(db.session, job)
        return jsonify(response), 202 if created else 200
    except IntegrityError:
        db.session.rollback()
        raise UploadError(
            "upload_conflict", "Upload registration conflicted; retry the same key.", 409
        ) from None
    finally:
        if not accepted:
            discard(bundle)


@uploads_api.get("/api/v1/uploads/<upload_id>")
@roles("staff", "admin")
def status(upload_id):
    job = job_for_upload(db.session, upload_id)
    require_dataset(job.dataset_id)
    return jsonify(serialize_job(db.session, job))


@uploads_api.post("/api/v1/uploads/<upload_id>/retry")
@roles("staff", "admin")
def retry(upload_id):
    job = job_for_upload(db.session, upload_id)
    require_dataset(job.dataset_id)
    # The exact worker lease prevents retrying an active import. An abruptly
    # exiting process releases its named lock, enabling explicit safe recovery.
    try:
        with import_lease(db.engine, "upload-job:" + str(job.id)):
            db.session.rollback()
            job = job_for_upload(db.session, upload_id, lock=True)
            require_dataset(job.dataset_id)
            result = job.result or {}
            if (
                job.state not in {"failed", "running"}
                or result.get("attempts", 0) >= MAX_ATTEMPTS
                or job.error_code == "upload_integrity"
            ):
                raise UploadError("job_not_retryable", "Upload cannot be retried in its current state.", 409)
            load_bundle(upload_id, job.configuration)
            job.state, job.error_code = "queued", None
            db.session.commit()
    except ImportBusyError:
        raise UploadError("worker_active", "Upload worker is still active.", 409) from None
    return jsonify(serialize_job(db.session, job)), 202
