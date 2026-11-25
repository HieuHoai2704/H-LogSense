"""Bounded, immutable upload staging and queued ingestion of known Loghub log formats.

Original files are never interpreted as paths or executed. CSV is explicitly a
raw_line container, not a guessed event schema. Trusted manifests bind original
bytes, normalized bytes and row mapping; workers recheck their hashes on retry.
"""

from contextlib import contextmanager
import csv
from datetime import timedelta
import hashlib
from itertools import chain
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import unicodedata
from uuid import uuid4
from zipfile import ZIP_STORED, ZipFile, ZipInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session
from werkzeug.exceptions import NotFound

from app.domain import UserDataset
from app.models import Dataset, LogEvent, ProcessingJob, SourceArtifact
from app.parsers.bgl import MAX_LINE_BYTES, VERSION as BGL_VERSION
from app.parsers.formats import BY_KEY, DETECT_SAMPLE, VERSIONS, detect, family, parse_line
from app.paths import LOCAL_DIR, UPLOADS_DIR
from app.permissions import InsecurePermissions, check_private
from app.security import Forbidden
from app.services.bgl_ingestion import (
    ImportBusyError,
    MixedFormatError,
    fingerprint,
    import_lease,
    ingest_bgl,
)
from app.services.redaction import redact

log = logging.getLogger("h_logsen.uploads")
UPLOAD_ROOT = UPLOADS_DIR
MAX_FILE_BYTES = 16 * 1024 * 1024
MAX_REQUEST_BYTES = 17 * 1024 * 1024
MAX_ROWS = 200000
MAX_ATTEMPTS = 3
TYPE = "upload-bgl-v1"
LABEL_SOURCE, LABEL_VERSION = "uploaded-bgl", "supplied"


class UploadError(Exception):
    def __init__(self, code, message, status=422, args=()):
        self.code, self.message, self.status, self.message_args = code, message, status, tuple(args)
        super().__init__(message)


def root_path():
    root = UPLOAD_ROOT.resolve()
    local = LOCAL_DIR.resolve()
    if not root.is_relative_to(local) or root == local:
        raise UploadError("upload_storage", "Upload storage is not an owned local directory.", 503)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    private_or_refuse(root)
    return root


def private_or_refuse(path):
    """Verify owner-only access; strict mode turns an exposed upload store into a 503."""
    try:
        check_private(path)
    except InsecurePermissions:
        raise UploadError("upload_storage", "Upload storage is readable by other accounts.", 503) from None


def directory(upload_id):
    if not isinstance(upload_id, str) or not re.fullmatch(r"[a-f0-9]{32}", upload_id):
        raise NotFound()
    root = root_path()
    candidate = root / upload_id
    if candidate.is_symlink():
        raise UploadError("upload_integrity", "Upload storage path changed.")
    result = candidate.resolve()
    if result.parent != root:
        raise UploadError("upload_integrity", "Upload storage path changed.")
    return result


def local_file(folder, name):
    candidate = folder / name
    if candidate.is_symlink():
        raise UploadError("upload_integrity", "Upload artifact path changed.")
    path = candidate.resolve()
    if path.parent != folder:
        raise UploadError("upload_integrity", "Upload artifact path changed.")
    return path


def filename(value):
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= 200
        or value.startswith(".")
        or any(c in value for c in ("/", "\\", ":"))
        or any(ord(c) < 32 or ord(c) == 127 for c in value)
        # Cc/Cf: C1 controls and bidi overrides (e.g. U+202E) can disguise the extension.
        or any(unicodedata.category(c) in {"Cc", "Cf"} for c in value)
    ):
        raise UploadError("invalid_filename", "Use a plain .txt, .log or .csv filename.", 400)
    try:
        value.encode("utf-8", errors="strict")
    except UnicodeEncodeError:
        raise UploadError("invalid_filename", "Filename must contain valid Unicode.", 400) from None
    extension = Path(value).suffix.lower()
    if extension not in {".txt", ".log", ".csv"}:
        raise UploadError(
            "unsupported_format", "Only UTF-8 .txt/.log log files or raw_line .csv files are supported.", 415
        )
    return value, extension


def protect_directory(folder):
    """Restrict original logs to the worker account before writing any bytes."""
    if os.name != "nt":
        folder.chmod(0o700)
        private_or_refuse(folder)
        return
    try:
        options = {"capture_output": True, "check": True, "creationflags": subprocess.CREATE_NO_WINDOW}
        identity = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], **options)
        matches = re.findall(rb"S-1-5-[0-9-]+", identity.stdout)
        if len(matches) != 1:
            raise ValueError("Current Windows identity is unavailable.")
        sid = matches[0].decode("ascii")
        subprocess.run(
            [
                "icacls",
                str(folder),
                "/inheritance:r",
                "/grant:r",
                "*" + sid + ":(OI)(CI)F",
                "*S-1-5-18:(OI)(CI)F",
            ],
            **options,
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        raise UploadError(
            "upload_storage", "Private upload storage permissions could not be established.", 503
        ) from None


def discard(bundle):
    """Remove only newly created unaccepted staging files, never accepted data."""
    folder = directory(bundle["upload_id"])
    for name in (
        "original.txt",
        "original.log",
        "original.csv",
        "normalized.zip",
        "normalized.log",
        "mapping.jsonl",
        "manifest.json",
    ):
        path = local_file(folder, name)
        if path.exists():
            path.unlink()
    folder.rmdir()


def _raw_lines(original):
    with original.open("rb") as stream:
        offset = 0
        for number in range(1, MAX_ROWS + 2):
            raw = stream.readline(MAX_LINE_BYTES + 1)
            if not raw:
                return
            # readline() only splits on LF: a CR-only (classic Mac) file would otherwise collapse into
            # one row, or be reported as too long. Check before the size limit for a precise error.
            if b"\r" in (raw[:-1] if raw.endswith(b"\n") else raw).rstrip(b"\r"):
                raise UploadError(
                    "invalid_line_break",
                    "Use LF or CRLF line endings; carriage-return-only files are not supported.",
                )
            if number > MAX_ROWS or len(raw) > MAX_LINE_BYTES:
                raise UploadError("upload_limit", "Uploaded rows exceed bounded line or row limits.")
            if number == 1 and raw.startswith(b"\xef\xbb\xbf"):
                raise UploadError(
                    "unsupported_encoding", "BGL TXT/LOG must be UTF-8 without a byte-order mark."
                )
            yield raw, {"original_line": number, "original_byte_offset": offset}
            offset += len(raw)


def _csv_lines(original):
    # field_size_limit is process-global; use a fixed bounded policy, never a
    # user-provided value. The accepted schema is exactly one raw_line column.
    csv.field_size_limit(MAX_LINE_BYTES)
    try:
        with original.open("r", encoding="utf-8-sig", newline="") as stream:
            reader = csv.reader(stream, strict=True)
            if next(reader, None) != ["raw_line"]:
                raise UploadError("unsupported_csv_schema", "CSV must have exactly one header: raw_line.")
            previous = reader.line_num
            for ordinal, row in enumerate(reader, 1):
                if not row:  # blank line (e.g. a trailing newline): nothing to import
                    previous = reader.line_num
                    continue
                if ordinal > MAX_ROWS or len(row) != 1:
                    raise UploadError(
                        "invalid_csv_row", "Each bounded CSV row must contain one raw_line field."
                    )
                value = row[0]
                if value.endswith("\r\n"):
                    value = value[:-2]
                elif value.endswith("\n") or value.endswith("\r"):
                    value = value[:-1]
                if "\n" in value or "\r" in value:
                    raise UploadError(
                        "invalid_csv_row", "raw_line must contain one BGL line, without embedded newlines."
                    )
                raw = value.encode("utf-8") + b"\n"
                if len(raw) > MAX_LINE_BYTES:
                    raise UploadError("upload_limit", "A decoded CSV raw_line exceeds the BGL line limit.")
                yield (
                    raw,
                    {
                        "csv_row": ordinal + 1,
                        "csv_physical_line_start": previous + 1,
                        "csv_physical_line_end": reader.line_num,
                    },
                )
                previous = reader.line_num
    except (csv.Error, UnicodeError):
        raise UploadError(
            "invalid_csv", "CSV must be bounded, well-formed UTF-8 with a raw_line column."
        ) from None


COPY_BLOCK = 65536


def copy_original(storage, path):
    """Copy the uploaded stream exactly, enforcing the size limit; returns (sha256 hex, bytes)."""
    digest, size = hashlib.sha256(), 0
    with path.open("xb") as output:
        for block in iter(lambda: storage.stream.read(COPY_BLOCK), b""):
            size += len(block)
            if size > MAX_FILE_BYTES:
                raise UploadError("file_too_large", "Uploaded file exceeds 16 MiB.", 413)
            digest.update(block)
            output.write(block)
    if not size:
        raise UploadError("empty_file", "Choose a nonempty UTF-8 log file.")
    return digest.hexdigest(), size


def check_encoding(raw):
    if raw.startswith(b"\xef\xbb\xbf"):
        raise UploadError("unsupported_encoding", "BGL records must not contain a byte-order mark.")
    if any(c < 32 and c not in (9, 10, 13) for c in raw):
        raise UploadError("unsupported_encoding", "Binary/control content is not supported.")
    try:
        raw.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        raise UploadError("unsupported_encoding", "Files must use valid UTF-8.") from None


SUPPORTED = "BGL, HDFS, Thunderbird, Spark, Zookeeper, Hadoop, OpenStack, Apache, HPC, Windows"


def recognise(lines):
    """The known log format of the first lines, and an iterator that replays them; never a guess."""
    head = []
    for item in lines:
        head.append(item)
        if len(head) >= DETECT_SAMPLE:
            break
    fmt = detect(raw for raw, _ in head)
    if fmt is None:
        raise UploadError(
            "unsupported_log_schema",
            "No supported log format recognised ({0}); arbitrary log schemas are not guessed.",
            args=(SUPPORTED,),
        )
    return fmt, chain(head, lines)


def normalize_lines(lines, normalized, mapping):
    """Write the log lines and a line-to-source mapping.

    Returns (format, valid, malformed, bytes, sha256 hex); every line is checked against one format."""
    fmt, lines = recognise(lines)
    valid = malformed = total_bytes = 0
    digest = hashlib.sha256()
    previous = None
    with normalized.open("xb") as output, mapping.open("x", encoding="utf-8", newline="\n") as rows:
        for number, (raw, reference) in enumerate(lines, 1):
            check_encoding(raw)
            record = parse_line(raw, number, total_bytes, fmt.version, previous)
            previous = record if record.error is None else None
            if record.error is None:
                valid += 1
            else:
                malformed += 1
            reference.update(bgl_line=number, bgl_byte_offset=total_bytes)
            rows.write(json.dumps(reference, separators=(",", ":")) + "\n")
            output.write(raw)
            digest.update(raw)
            total_bytes += len(raw)
            if total_bytes > MAX_FILE_BYTES:
                raise UploadError("upload_limit", "Decoded log content exceeds 16 MiB.")
    return fmt, valid, malformed, total_bytes, digest.hexdigest()


def write_archive(normalized, archive, member):
    """A stored (uncompressed) single-member ZIP with fixed metadata, so equal input gives equal bytes."""
    info = ZipInfo(member, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = ZIP_STORED
    info.external_attr = 0o600 << 16
    with ZipFile(archive, "x") as zipped, normalized.open("rb") as content, zipped.open(info, "w") as output:
        for block in iter(lambda: content.read(COPY_BLOCK), b""):
            output.write(block)


def stage_file(storage):
    """Stage one upload: original, normalized log ZIP, line mapping and manifest, owner-only.

    Nothing is imported here; a worker ingests the staged bundle later. Any failure removes the bundle.
    """
    original_name, extension = filename(storage.filename)
    upload_id = uuid4().hex
    folder = directory(upload_id)
    folder.mkdir(mode=0o700)
    bundle = {"upload_id": upload_id}
    lines = None
    try:
        protect_directory(folder)
        original = local_file(folder, "original" + extension)
        original_sha256, size = copy_original(storage, original)
        normalized = local_file(folder, "normalized.log")
        mapping = local_file(folder, "mapping.jsonl")
        lines = _csv_lines(original) if extension == ".csv" else _raw_lines(original)
        fmt, valid, malformed, total_bytes, normalized_sha256 = normalize_lines(lines, normalized, mapping)
        member = upload_id + "/" + fmt.member
        archive = local_file(folder, "normalized.zip")
        write_archive(normalized, archive, member)
        normalized.unlink()  # Derived staging copy only; original and ZIP persist.
        manifest = {
            "version": TYPE,
            "upload_id": upload_id,
            "original_filename": original_name,
            "original_key": original.name,
            "original_bytes": size,
            "original_sha256": original_sha256,
            "format": extension[1:],
            "normalized_sha256": normalized_sha256,
            "normalized_bytes": total_bytes,
            "archive_sha256": fingerprint(archive),
            "mapping_sha256": fingerprint(mapping),
            "member": member,
            "total_lines": valid + malformed,
            "valid_lines": valid,
            "malformed_rows": malformed,
            "log_format": fmt.key,
            "parser_version": fmt.version,
            "label_source": label_source(fmt.key),
            "label_version": LABEL_VERSION,
            "normalization": (
                "CSV raw_line container decoded as UTF-8; at most one terminal CRLF/LF/CR removed; LF appended per row. Original CSV bytes retained; CSV row/physical-line mapping is not a CSV byte offset."
                if extension == ".csv"
                else "Log content bytes preserved exactly; ZIP is a server-created container."
            ),
        }
        path = local_file(folder, "manifest.json")
        path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n")
        if os.name != "nt":
            for stored_path in folder.iterdir():
                stored_path.chmod(0o600)
                private_or_refuse(stored_path)
        bundle.update(manifest=manifest, manifest_sha256=fingerprint(path))
        return bundle
    except Exception:
        # A generator paused at yield still owns its input file. Close it before
        # cleanup, otherwise Windows correctly refuses to unlink the open file.
        if lines is not None:
            lines.close()
        discard(bundle)
        raise


def load_bundle(upload_id, expected=None):
    folder = directory(upload_id)
    manifest_path = local_file(folder, "manifest.json")
    if not manifest_path.is_file() or manifest_path.stat().st_size > 16384:
        raise UploadError("upload_integrity", "Upload manifest is unavailable or changed.")
    if expected is not None and expected.get("manifest_sha256") != fingerprint(manifest_path):
        raise UploadError("upload_integrity", "Upload manifest checksum changed.")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (UnicodeError, ValueError):
        raise UploadError("upload_integrity", "Upload manifest is malformed.") from None
    if manifest.get("version") != TYPE or manifest.get("upload_id") != upload_id:
        raise UploadError("upload_integrity", "Upload identity changed.")
    _, extension = filename(manifest.get("original_filename"))
    fmt = BY_KEY.get(manifest.get("log_format", "bgl"))
    version = manifest.get("parser_version", BGL_VERSION)
    if (
        fmt is None
        or version not in VERSIONS
        or family(version) != fmt.key
        or manifest.get("original_key") != "original" + extension
        or manifest.get("member") != upload_id + "/" + fmt.member
    ):
        raise UploadError("upload_integrity", "Upload artifact identity changed.")
    checks = [
        ("original" + extension, "original_sha256", MAX_FILE_BYTES),
        ("normalized.zip", "archive_sha256", MAX_FILE_BYTES + 2048),
        ("mapping.jsonl", "mapping_sha256", 64 * 1024 * 1024),
    ]
    for name, key, maximum in checks:
        path = local_file(folder, name)
        if not path.is_file() or path.stat().st_size > maximum or fingerprint(path) != manifest.get(key):
            raise UploadError("upload_integrity", "Upload artifact checksum changed; no data was replaced.")
    if expected is not None and (
        expected.get("manifest_sha256") != fingerprint(manifest_path)
        or any(
            expected.get(key) != manifest.get(key)
            for key in ("original_sha256", "original_filename", "format", "archive_sha256")
        )
    ):
        raise UploadError("upload_integrity", "Upload differs from the queued immutable manifest.")
    return manifest, folder


def job_for_upload(session, upload_id, *, lock=False):
    if not isinstance(upload_id, str) or not re.fullmatch(r"[a-f0-9]{32}", upload_id):
        raise NotFound()
    # upload_id is an indexed generated column (migration 0005): no full scan, no table-wide locks.
    query = select(ProcessingJob).where(
        ProcessingJob.upload_id == upload_id,
        ProcessingJob.kind == "parsing",
        ProcessingJob.configuration["type"].as_string() == TYPE,
    )
    if lock:
        query = query.with_for_update()
    job = session.scalar(query)
    if job is None:
        raise NotFound()
    return job


def label_source(log_format):
    """Labels inside an uploaded file are user-supplied; BGL keeps its historical source name."""
    return LABEL_SOURCE if log_format == "bgl" else "uploaded-" + log_format


def manifest_format(manifest):
    return manifest.get("log_format", "bgl"), manifest.get("parser_version", BGL_VERSION)


def queue_upload(session, actor, dataset_id, key, bundle, analysis=None):
    """Queue one staged file. ``analysis`` = {"batch": key, "total": n} asks the worker to run the
    detectors once all n files of that batch are imported."""
    if (
        actor is None
        or not actor.active
        or actor.role not in {"staff", "admin"}
        or session.scalar(
            select(UserDataset.id).where(
                UserDataset.user_id == actor.id, UserDataset.dataset_id == dataset_id
            )
        )
        is None
    ):
        raise Forbidden()
    dataset = session.scalar(select(Dataset).where(Dataset.id == dataset_id).with_for_update())
    if dataset is None or dataset.state == "archived":
        raise UploadError("dataset_unavailable", "Dataset is unavailable for ingestion.", 409)
    key_hash = hashlib.sha256(key.encode("utf-8")).hexdigest()
    job_key = "upload:" + key_hash
    existing = session.scalar(
        select(ProcessingJob)
        .where(ProcessingJob.dataset_id == dataset_id, ProcessingJob.job_key == job_key)
        .with_for_update()
    )
    manifest = bundle["manifest"]
    if existing is not None:
        old = existing.configuration or {}
        if old.get("type") != TYPE or any(
            old.get(k) != manifest.get(k) for k in ("original_sha256", "original_filename", "format")
        ):
            raise UploadError(
                "idempotency_conflict", "This key already refers to different content or metadata.", 409
            )
        return existing, False
    config = {
        key: manifest[key]
        for key in (
            "upload_id",
            "original_sha256",
            "original_filename",
            "original_bytes",
            "normalized_sha256",
            "format",
            "archive_sha256",
            "total_lines",
            "valid_lines",
            "malformed_rows",
            "member",
        )
    }
    log_format, parser_version = manifest_format(manifest)
    config.update(
        type=TYPE,
        manifest_sha256=bundle["manifest_sha256"],
        submitted_by=actor.id,
        log_format=log_format,
        parser_version=parser_version,
    )
    if analysis is not None:
        config["analysis"] = {"batch": analysis["batch"], "total": analysis["total"]}
    job = ProcessingJob(
        dataset_id=dataset_id,
        kind="parsing",
        state="queued",
        job_key=job_key,
        configuration=config,
        result={"attempts": 0},
    )
    session.add(job)
    session.flush()
    return job, True


def serialize_job(session, job):
    config, result = job.configuration or {}, job.result or {}
    artifact = session.scalar(
        select(SourceArtifact).where(
            SourceArtifact.dataset_id == job.dataset_id, SourceArtifact.artifact_key == config["member"]
        )
    )
    count = artifact.checkpoint_line if artifact else job.processed_count
    return {
        "upload_id": config["upload_id"],
        "job_id": job.id,
        "dataset_id": job.dataset_id,
        "original_sha256": config["original_sha256"],
        "state": job.state,
        "processed_count": count,
        "total_lines": config["total_lines"],
        "parsed_events": artifact.parsed_count if artifact else 0,
        "malformed_rows": artifact.malformed_count if artifact else 0,
        "error_code": job.error_code,
        "child_import_job_id": result.get("child_import_job_id"),
        "log_format": config.get("log_format", "bgl"),
        "log_format_name": BY_KEY[config.get("log_format", "bgl")].name,
        "analysis_jobs": analysis_jobs(session, job),
        "attempts": result.get("attempts", 0),
        "can_retry": job.state in {"running", "failed"}
        and result.get("attempts", 0) < MAX_ATTEMPTS
        and job.error_code != "upload_integrity",
        "status_url": "/api/v1/uploads/" + config["upload_id"],
        "provenance": redact(
            {
                key: config[key]
                for key in (
                    "original_filename",
                    "original_bytes",
                    "original_sha256",
                    "normalized_sha256",
                    "format",
                )
            }
            | {"label_source": label_source(config.get("log_format", "bgl")), "label_version": LABEL_VERSION}
        ),
    }


@contextmanager
def mapping_reader(folder, manifest):
    with local_file(folder, "mapping.jsonl").open(encoding="utf-8") as stream:
        iterator = (json.loads(line) for line in stream)
        current = None

        def metadata(record):
            nonlocal current
            while current is None or current["bgl_line"] < record.line_number:
                current = next(iterator)
            if current["bgl_line"] != record.line_number:
                raise UploadError("upload_integrity", "Upload source mapping changed.")
            return dict(
                current,
                upload_id=manifest["upload_id"],
                original_sha256=manifest["original_sha256"],
                original_filename=manifest["original_filename"],
                format=manifest["format"],
                label_source=label_source(manifest_format(manifest)[0]),
                label_version=LABEL_VERSION,
            )

        yield metadata


def run_once(engine):
    with Session(engine) as session:
        candidate = session.scalar(
            select(ProcessingJob.id)
            .where(
                ProcessingJob.kind == "parsing",
                ProcessingJob.state == "queued",
                ProcessingJob.configuration["type"].as_string() == TYPE,
            )
            .order_by(ProcessingJob.id)
            .limit(1)
        )
    if candidate is None:
        return False
    try:
        with import_lease(engine, "upload-job:" + str(candidate)):
            return execute_job(engine, candidate)
    except RuntimeError:
        return False


def execute_job(engine, job_id):
    with Session(engine) as session, session.begin():
        job = session.scalar(
            select(ProcessingJob)
            .where(
                ProcessingJob.id == job_id, ProcessingJob.kind == "parsing", ProcessingJob.state == "queued"
            )
            .with_for_update()
        )
        if job is None or (job.configuration or {}).get("type") != TYPE:
            return False
        config = dict(job.configuration)
        result = dict(job.result or {})
        if result.get("attempts", 0) >= MAX_ATTEMPTS:
            job.state, job.error_code = "failed", "retry_limit"
            return True
        result["attempts"] = result.get("attempts", 0) + 1
        job.result, job.state, job.error_code = result, "running", None
        dataset_id = job.dataset_id
    try:
        manifest, folder = load_bundle(config["upload_id"], config)

        def progress(value):
            with Session(engine) as session, session.begin():
                outer = session.get(ProcessingJob, job_id)
                outer.processed_count = value["line"]

        def started(inner_id):
            with Session(engine) as session, session.begin():
                outer = session.get(ProcessingJob, job_id)
                outer.result = dict(outer.result or {}, child_import_job_id=inner_id)

        log_format, parser_version = manifest_format(manifest)
        with mapping_reader(folder, manifest) as metadata:
            imported = ingest_bgl(
                engine,
                dataset_id,
                local_file(folder, "normalized.zip"),
                member=manifest["member"],
                progress=progress,
                job_started=started,
                event_metadata=metadata,
                label_source=label_source(log_format),
                label_version=LABEL_VERSION,
                parser_version=parser_version,
            )
        with Session(engine) as session, session.begin():
            outer = session.get(ProcessingJob, job_id)
            outer.state, outer.processed_count = "completed", imported["physical_lines"]
            outer.result = dict(outer.result or {}, **imported, stage="completed")
    except Exception as error:
        code = (
            error.code
            if isinstance(error, UploadError)
            else "dataset_busy"
            if isinstance(error, ImportBusyError)
            else "mixed_log_formats"
            if isinstance(error, MixedFormatError)
            else "upload_ingestion_failed"
        )
        if code == "upload_ingestion_failed":
            log.exception("upload job %s failed", job_id)
        else:
            log.warning("upload job %s failed: %s", job_id, code)
        with Session(engine) as session, session.begin():
            outer = session.get(ProcessingJob, job_id)
            outer.state, outer.error_code = "failed", code
    queue_batch_analysis(engine, job_id)
    return True


AUTO_DETECTORS = ("rule", "isolation_forest")
LONG_SPAN = timedelta(hours=12)
MAX_SPAN = timedelta(days=365)  # whole days, aligned to any window width, inside the 366-day run limit


def batch_jobs(session, dataset_id, batch):
    return list(
        session.scalars(
            select(ProcessingJob).where(
                ProcessingJob.dataset_id == dataset_id,
                ProcessingJob.kind == "parsing",
                ProcessingJob.configuration[("analysis", "batch")].as_string() == batch,
            )
        )
    )


def analysis_key(batch, detector):
    return f"auto:{batch}:{detector}"[:100]


def analysis_jobs(session, job):
    """The detector jobs a batch queued after its files were imported (none yet: an empty list)."""
    batch = ((job.configuration or {}).get("analysis") or {}).get("batch")
    if not batch:
        return []
    rows = session.scalars(
        select(ProcessingJob).where(
            ProcessingJob.dataset_id == job.dataset_id,
            ProcessingJob.job_key.in_([analysis_key(batch, d) for d in AUTO_DETECTORS]),
        )
    )
    return [
        {
            "job_id": row.id,
            "detector": row.configuration.get("detector"),
            "state": row.state,
            "error_code": row.error_code,
            "anomalies": (row.result or {}).get("anomalies"),
        }
        for row in sorted(rows, key=lambda row: row.id)
    ]


def queue_batch_analysis(engine, job_id):
    """When every file of a batch has finished (imported or failed) and at least one was imported,
    queue the rule and Isolation Forest detectors once. Windows are 5 minutes, or 1 minute for logs
    that span less than 12 hours, so short logs still split into train, validation and test; a log
    longer than a year is analysed over its latest 365 days."""
    with Session(engine) as session, session.begin():
        job = session.get(ProcessingJob, job_id)
        analysis = (job.configuration or {}).get("analysis") if job is not None else None
        if not analysis:
            return []
        dataset = session.scalar(select(Dataset).where(Dataset.id == job.dataset_id).with_for_update())
        jobs = batch_jobs(session, job.dataset_id, analysis["batch"])
        if len(jobs) < analysis["total"] or any(j.state not in {"completed", "failed"} for j in jobs):
            return []
        if not any(j.state == "completed" for j in jobs) or dataset is None:
            return []
        first, last = session.execute(
            select(func.min(LogEvent.timestamp), func.max(LogEvent.timestamp)).where(
                LogEvent.dataset_id == dataset.id
            )
        ).one()
        window = 300 if first is not None and last - first >= LONG_SPAN else 60
        configuration = {"window_seconds": window}
        if first is not None and last - first > MAX_SPAN:
            # A detector run covers at most 366 days: analyse the latest year of the log.
            from app.services.investigation import iso
            from app.services.window_detection import EPOCH, second

            end = EPOCH + timedelta(seconds=(second(last) // window + 1) * window)
            configuration.update(start_time=iso(end - MAX_SPAN), end_time=iso(end))
        queued = []
        for detector in AUTO_DETECTORS:
            key = analysis_key(analysis["batch"], detector)
            exists = session.scalar(
                select(ProcessingJob.id).where(
                    ProcessingJob.dataset_id == dataset.id, ProcessingJob.job_key == key
                )
            )
            if exists is None:
                row = ProcessingJob(
                    dataset_id=dataset.id,
                    kind="analysis",
                    state="queued",
                    job_key=key,
                    configuration={"detector": detector, **configuration},
                )
                session.add(row)
                session.flush()
                queued.append(row.id)
        return queued
