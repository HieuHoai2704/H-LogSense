"""Bounded log ZIP import (BGL or another known Loghub format). Data, counters and checkpoint commit
atomically, and a dataset keeps one log format."""

from contextlib import contextmanager
import hashlib
from itertools import islice
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

from sqlalchemy import insert, select, text, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models import (
    Dataset,
    GroundTruthLabel,
    LogEvent,
    ProcessingJob,
    RawLogRecord,
    SourceArtifact,
)
from app.parsers.bgl import VERSION
from app.parsers.formats import VERSIONS, family, is_continuation, iter_records


class ImportBusyError(RuntimeError):
    """Another live process owns the requested connection-bound import lease."""


class MixedFormatError(ValueError):
    """The dataset already holds events of another log format."""


def fingerprint(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def validate_member(member):
    key = PurePosixPath(member)
    if (
        not member
        or len(member) > 200
        or key.is_absolute()
        or ".." in key.parts
        or "\\" in member
        or ":" in member
    ):
        raise ValueError("Invalid archive member.")


@contextmanager
def import_lease(engine, dataset_id):
    """Connection-owned MySQL lease; process exit releases it automatically."""
    lock = "lsi:" + hashlib.sha256(f"{engine.url.database}:{dataset_id}".encode()).hexdigest()[:60]
    with engine.connect() as connection:
        acquired = connection.execute(text("SELECT GET_LOCK(:key, 0)"), {"key": lock}).scalar_one()
        connection.commit()
        if acquired != 1:
            raise ImportBusyError("An import already owns this dataset.")
        try:
            yield
        finally:
            try:
                connection.execute(text("SELECT RELEASE_LOCK(:key)"), {"key": lock})
                connection.commit()
            except SQLAlchemyError:
                pass  # connection lost: MySQL already released the lock; keep the original error


def ingest_bgl(
    engine,
    dataset_id,
    archive,
    *,
    member="BGL.log",
    limit=None,
    batch_size=500,
    progress=None,
    before_commit=None,
    label_source="loghub-bgl",
    label_version="original",
    event_metadata=None,
    job_started=None,
    parser_version=VERSION,
):
    with import_lease(engine, dataset_id):
        return _ingest_bgl(
            engine,
            dataset_id,
            archive,
            member=member,
            limit=limit,
            batch_size=batch_size,
            progress=progress,
            before_commit=before_commit,
            label_source=label_source,
            label_version=label_version,
            event_metadata=event_metadata,
            job_started=job_started,
            parser_version=parser_version,
        )


MAX_MEMBER_BYTES = 10 * 1024**3
MAX_BATCH_BYTES = 8 * 1024 * 1024


def check_import_options(batch_size, limit, label_source, label_version, event_metadata, member):
    if not 1 <= batch_size <= 2000 or (limit is not None and limit < 1):
        raise ValueError("Invalid import limits.")
    if any(
        not isinstance(value, str) or not 1 <= len(value) <= 64 for value in (label_source, label_version)
    ):
        raise ValueError("Invalid supplied label provenance.")
    if event_metadata is not None and not callable(event_metadata):
        raise ValueError("Event metadata must be a trusted callable.")
    validate_member(member)


def start_import(engine, dataset_id, member, checksum, size, parser_version=VERSION):
    """Register (or resume) the artifact and open an ingestion job; returns (artifact id, parser version, job id).

    A changed archive, an unknown parser version or a second log format in the dataset is rejected.
    Holding the exclusive lease proves no earlier import worker is alive, so its 'running' jobs are
    marked interrupted."""
    if parser_version not in VERSIONS:
        raise ValueError("Unsupported parser version.")
    with Session(engine) as session, session.begin():
        dataset = session.scalar(select(Dataset).where(Dataset.id == dataset_id).with_for_update())
        if dataset is None or dataset.state == "archived":
            raise ValueError("Dataset unavailable.")
        artifact = session.scalar(
            select(SourceArtifact).where(
                SourceArtifact.dataset_id == dataset_id, SourceArtifact.artifact_key == member
            )
        )
        if artifact is None:
            formats = set(
                session.scalars(
                    select(SourceArtifact.parser_version).where(SourceArtifact.dataset_id == dataset_id)
                )
            )
            if any(family(version) != family(parser_version) for version in formats if version in VERSIONS):
                raise MixedFormatError("This dataset holds another log format; register a new dataset.")
            artifact = SourceArtifact(
                dataset_id=dataset_id,
                artifact_key=member,
                sha256=checksum,
                byte_length=size,
                parser_version=parser_version,
            )
            session.add(artifact)
            session.flush()
        elif (
            (artifact.sha256, artifact.byte_length)
            != (
                checksum,
                size,
            )
            or artifact.parser_version not in VERSIONS
            or family(artifact.parser_version) != family(parser_version)
        ):
            raise ValueError("Artifact or parser changed; register a new dataset.")
        session.execute(
            update(ProcessingJob)
            .where(
                ProcessingJob.dataset_id == dataset_id,
                ProcessingJob.kind == "ingestion",
                ProcessingJob.state == "running",
            )
            .values(state="failed", error_code="worker_interrupted")
        )
        job = ProcessingJob(dataset_id=dataset_id, kind="ingestion", state="running")
        session.add(job)
        session.flush()
        # Resume with the version the artifact started with, so one dataset never mixes versions.
        return artifact.id, artifact.parser_version, job.id


MAX_TAIL = 5000  # continuation lines a batch may add after ``count`` to finish a stack trace


def read_batch(stream, artifact, count, parser_version):
    """Up to ``count`` records after the artifact's checkpoint, at most MAX_BATCH_BYTES (at least one).

    A batch never ends inside a multi-line record: continuation lines need their header line, which the
    next batch could not see, so up to MAX_TAIL of them are added after the limits."""
    stream.seek(artifact.checkpoint_byte)
    iterator = iter_records(
        stream,
        first_line=artifact.checkpoint_line + 1,
        byte_offset=artifact.checkpoint_byte,
        version=parser_version,
    )
    records, batch_bytes = [], 0
    for record in islice(iterator, count + MAX_TAIL):
        full = len(records) >= count or (records and batch_bytes + len(record.raw) > MAX_BATCH_BYTES)
        if full and not is_continuation(record):
            break
        records.append(record)
        batch_bytes += len(record.raw)
    return records


def store_batch(session, dataset_id, artifact_id, parser_version, records, labels, event_metadata):
    """Insert raw rows for every record, events for the valid ones and their supplied labels (kept apart
    from features). Returns the number of valid records."""
    label_source, label_version = labels
    session.execute(
        insert(RawLogRecord),
        [
            dict(
                dataset_id=dataset_id,
                artifact_id=artifact_id,
                line_number=r.line_number,
                byte_offset=r.byte_offset,
                raw_bytes=r.raw,
                parse_error=r.error,
            )
            for r in records
        ],
    )
    raw_ids = dict(
        session.execute(
            select(RawLogRecord.line_number, RawLogRecord.id).where(
                RawLogRecord.dataset_id == dataset_id,
                RawLogRecord.artifact_id == artifact_id,
                RawLogRecord.line_number >= records[0].line_number,
                RawLogRecord.line_number <= records[-1].line_number,
            )
        ).all()
    )
    valid = [r for r in records if r.error is None]
    if not valid:
        return 0
    session.execute(
        insert(LogEvent),
        [
            dict(
                dataset_id=dataset_id,
                raw_id=raw_ids[r.line_number],
                parser_version=parser_version,
                emit_index=0,
                timestamp=r.timestamp,
                raw_timestamp=r.raw_timestamp,
                host=r.host,
                service=r.service,
                severity=r.severity,
                message=r.message,
                attributes=dict(r.attributes, upload=event_metadata(r)) if event_metadata else r.attributes,
            )
            for r in valid
        ],
    )
    event_ids = dict(
        session.execute(
            select(LogEvent.raw_id, LogEvent.id).where(
                LogEvent.dataset_id == dataset_id,
                LogEvent.raw_id.in_([raw_ids[r.line_number] for r in valid]),
            )
        ).all()
    )
    labelled = [r for r in valid if r.label is not None]  # formats without a label column store none
    if labelled:
        session.execute(
            insert(GroundTruthLabel),
            [
                dict(
                    dataset_id=dataset_id,
                    event_id=event_ids[raw_ids[r.line_number]],
                    source=label_source,
                    version=label_version,
                    label=r.label,
                )
                for r in labelled
            ],
        )
    return len(valid)


def _ingest_bgl(
    engine,
    dataset_id,
    archive,
    *,
    member="BGL.log",
    limit=None,
    batch_size=500,
    progress=None,
    before_commit=None,
    label_source="loghub-bgl",
    label_version="original",
    event_metadata=None,
    job_started=None,
    parser_version=VERSION,
):
    """Import up to an absolute physical-line checkpoint; None means EOF.

    Serialize per dataset with SELECT FOR UPDATE. Retrying the same immutable
    artifact/parser resumes committed progress; changed content is rejected.
    An archive is an operator-supplied local input, never an HTTP filename.
    Each batch commits its rows, counters and checkpoint together.
    """
    check_import_options(batch_size, limit, label_source, label_version, event_metadata, member)
    archive = Path(archive)
    checksum = fingerprint(archive)
    with ZipFile(archive) as zipped:
        info = zipped.getinfo(member)
        if info.is_dir() or info.file_size > MAX_MEMBER_BYTES:
            raise ValueError("Invalid archive member size.")
        artifact_id, parser_version, job_id = start_import(
            engine, dataset_id, member, checksum, info.file_size, parser_version
        )
        try:
            if job_started:
                job_started(job_id)
            with zipped.open(info) as stream:
                while True:
                    with Session(engine) as session, session.begin():
                        dataset = session.scalar(
                            select(Dataset).where(Dataset.id == dataset_id).with_for_update()
                        )
                        if dataset.state == "archived":
                            raise ValueError("Dataset archived while importing.")
                        artifact = session.get(SourceArtifact, artifact_id)
                        if limit is not None and artifact.checkpoint_line >= limit:
                            session.get(ProcessingJob, job_id).state = "completed"
                            break
                        count = (
                            batch_size if limit is None else min(batch_size, limit - artifact.checkpoint_line)
                        )
                        records = read_batch(stream, artifact, count, parser_version)
                        if not records:
                            dataset.state = "imported"
                            session.get(ProcessingJob, job_id).state = "completed"
                            break
                        valid = store_batch(
                            session,
                            dataset_id,
                            artifact_id,
                            parser_version,
                            records,
                            (label_source, label_version),
                            event_metadata,
                        )
                        artifact.checkpoint_line = records[-1].line_number
                        artifact.checkpoint_byte = records[-1].byte_offset + len(records[-1].raw)
                        artifact.parsed_count += valid
                        artifact.malformed_count += len(records) - valid
                        dataset.input_revision += 1
                        dataset.state = (
                            "imported" if artifact.checkpoint_byte == info.file_size else "partial"
                        )
                        session.get(ProcessingJob, job_id).processed_count += len(records)
                        if before_commit:
                            before_commit(artifact.checkpoint_line)
                        checkpoint = artifact.checkpoint_line
                    # Progress is observable only after commit, never before.
                    if progress:
                        progress(
                            {"line": checkpoint, "total_bytes": info.file_size, "dataset_id": dataset_id}
                        )
        except Exception:
            with Session(engine) as session, session.begin():
                job = session.get(ProcessingJob, job_id)
                job.state, job.error_code = "failed", "import_failed"
            raise
    with Session(engine) as session:
        artifact = session.get(SourceArtifact, artifact_id)
        return dict(
            dataset_id=dataset_id,
            physical_lines=artifact.checkpoint_line,
            parsed_events=artifact.parsed_count,
            malformed_rows=artifact.malformed_count,
            checkpoint_byte=artifact.checkpoint_byte,
        )
