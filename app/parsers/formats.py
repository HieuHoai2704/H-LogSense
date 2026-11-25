"""Known Loghub log formats, recognised by their fixed header layout. Arbitrary schemas are never guessed.

Every format turns one physical line into the same record shape (timestamp, host, service, severity,
message, label). The stored event keeps the parser version, and a dataset keeps one format.

Time: Loghub sources give either a Unix epoch (BGL, Thunderbird, HPC) or a printed wall clock without a
time zone (the others). Wall clocks are stored as UTC and marked ``wall_clock_assumed_utc``.

Host: detectors compare windows per host. Formats without a host field use, in order, the first IPv4
address in the line, the component, then the format name, so every event belongs to one entity.

Continuation lines: Java logs (Hadoop, Spark, Zookeeper) write a stack trace below a header line
("\tat ...", "Caused by: ...", "java.net.SomeException: ..."). Such a line, directly after a valid line,
becomes its own event with the header's time, host, component and level, and records the header's line
number. It is never accepted without a header above it.
"""

from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
import re
from typing import Any, BinaryIO

from app.parsers import bgl

MAX_LINE_BYTES = bgl.MAX_LINE_BYTES
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
IPV4 = re.compile(r"(?<![\d.])((?:25[0-5]|2[0-4]\d|1?\d?\d)(?:\.(?:25[0-5]|2[0-4]\d|1?\d?\d)){3})(?![\d.])")
LIMITS = (("host", 128), ("service", 128), ("severity", 32), ("label", 128))
DETECT_SAMPLE = 200  # lines read to recognise a format
DETECT_MINIMUM = 0.5  # share of sample lines a format must parse (malformed rows are kept and counted)


@dataclass(frozen=True)
class LogRecord:
    line_number: int
    byte_offset: int
    raw: bytes
    timestamp: datetime | None = None
    raw_timestamp: str | None = None
    label: str | None = None
    host: str | None = None
    service: str | None = None
    severity: str | None = None
    message: str | None = None
    attributes: dict[str, str] | None = None
    error: str | None = None


@dataclass(frozen=True)
class LogFormat:
    key: str
    name: str
    version: str
    pattern: re.Pattern[str]
    build: Callable[[re.Match[str]], dict[str, Any]]
    member: str  # archive member name of an uploaded file
    continuation: re.Pattern[str] | None = None  # lines that continue the record above (stack traces)


JAVA_CONTINUATION = re.compile(
    r"(?:\s|Caused by: |\.\.\. \d+ more|[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)+(?:Exception|Error)\b)"
)


def wall(text: str, layout: str) -> datetime:
    return datetime.strptime(text, layout).replace(tzinfo=timezone.utc)


def epoch(text: str) -> datetime:
    if not text.isascii() or not text.isdigit() or not 9 <= len(text) <= 11:
        raise ValueError("Invalid epoch.")
    return EPOCH + timedelta(seconds=int(text))


def entity(*candidates: str | None, message: str = "", fallback: str) -> str:
    """The host, else the first IPv4 address in the line, else the component, else the format."""
    if candidates and candidates[0]:
        return candidates[0]
    found = IPV4.search(message)
    if found:
        return found.group(1)
    return next((value for value in candidates[1:] if value), fallback)


SEVERITY_ALIASES = {"WARN": "WARNING"}


def level(text: str | None) -> str | None:
    """Upper-case level; WARN is written WARNING as in BGL so facets and features agree."""
    if not text:
        return None
    upper = text.upper()
    return SEVERITY_ALIASES.get(upper, upper)


def _hdfs(m: re.Match[str]) -> dict[str, Any]:
    date, clock, pid, lvl, component, message = m.groups()
    return dict(
        timestamp=wall(date + clock, "%y%m%d%H%M%S"),
        raw_timestamp=date + " " + clock,
        host=entity(None, component, message=message, fallback="hdfs"),
        service=component,
        severity=level(lvl),
        message=message,
        attributes={"pid": pid},
    )


def _thunderbird(m: re.Match[str]) -> dict[str, Any]:
    label, stamp, date, node, month, day, clock, location, component, pid, message = m.groups()
    timestamp = epoch(stamp)
    printed = datetime.strptime(date, "%Y.%m.%d").replace(tzinfo=timezone.utc)
    if abs(timestamp - printed - timedelta(hours=12)) > timedelta(days=1.5):
        raise ValueError("Epoch far from the printed date.")
    return dict(
        timestamp=timestamp,
        raw_timestamp=f"{date} {month} {day} {clock}",
        label=label,
        host=node,
        service=component,
        severity=None,
        message=message,
        attributes={
            "epoch": stamp,
            "location": location,
            "pid": pid or "",
            "timestamp_policy": "epoch_seconds_utc",
        },
    )


def _spark(m: re.Match[str]) -> dict[str, Any]:
    date, clock, lvl, component, message = m.groups()
    return dict(
        timestamp=wall(date + " " + clock, "%y/%m/%d %H:%M:%S"),
        raw_timestamp=date + " " + clock,
        host=entity(None, component, message=message, fallback="spark"),
        service=component,
        severity=level(lvl),
        message=message,
    )


def _zookeeper(m: re.Match[str]) -> dict[str, Any]:
    date, clock, millis, lvl, node, component, line, message = m.groups()
    return dict(
        timestamp=wall(f"{date} {clock}.{millis}", "%Y-%m-%d %H:%M:%S.%f"),
        raw_timestamp=f"{date} {clock},{millis}",
        host=entity(None, component, message=node + " " + message, fallback="zookeeper"),
        service=component,
        severity=level(lvl),
        message=message,
        attributes={"node": node, "line": line},
    )


def _hadoop(m: re.Match[str]) -> dict[str, Any]:
    date, clock, millis, lvl, process, component, message = m.groups()
    return dict(
        timestamp=wall(f"{date} {clock}.{millis}", "%Y-%m-%d %H:%M:%S.%f"),
        raw_timestamp=f"{date} {clock},{millis}",
        host=entity(None, component, message=message, fallback="hadoop"),
        service=component,
        severity=level(lvl),
        message=message,
        attributes={"process": process},
    )


def _openstack(m: re.Match[str]) -> dict[str, Any]:
    record, date, clock, pid, lvl, component, address, message = m.groups()
    return dict(
        timestamp=wall(f"{date} {clock}", "%Y-%m-%d %H:%M:%S.%f"),
        raw_timestamp=f"{date} {clock}",
        host=entity(None, component, message=message, fallback="openstack"),
        service=component,
        severity=level(lvl),
        message=message,
        attributes={"log_record": record, "pid": pid, "address": address or ""},
    )


def _apache(m: re.Match[str]) -> dict[str, Any]:
    stamp, lvl, message = m.groups()
    return dict(
        timestamp=wall(stamp, "%a %b %d %H:%M:%S %Y"),
        raw_timestamp=stamp,
        host=entity(None, message=message, fallback="apache"),
        service="httpd",
        severity=level(lvl),
        message=message,
    )


def _hpc(m: re.Match[str]) -> dict[str, Any]:
    log_id, node, component, state, stamp, flag, message = m.groups()
    return dict(
        timestamp=epoch(stamp),
        raw_timestamp=stamp,
        host=node,
        service=component,
        severity=None,
        message=message,
        attributes={"log_id": log_id, "state": state, "flag": flag, "timestamp_policy": "epoch_seconds_utc"},
    )


def _windows(m: re.Match[str]) -> dict[str, Any]:
    stamp, lvl, component, message = m.groups()
    return dict(
        timestamp=wall(stamp, "%Y-%m-%d %H:%M:%S"),
        raw_timestamp=stamp,
        host=entity(None, component, message=message, fallback="windows"),
        service=component,
        severity=level(lvl),
        message=message,
    )


FORMATS: tuple[LogFormat, ...] = (
    LogFormat(
        "hdfs",
        "HDFS (Hadoop file system)",
        "hdfs-1.0.0",
        re.compile(r"(\d{6}) (\d{6}) (\d+) ([A-Z]+) ([^:\s]+): ?(.*)"),
        _hdfs,
        "hdfs.log",
    ),
    LogFormat(
        "thunderbird",
        "Thunderbird (supercomputer)",
        "thunderbird-1.0.0",
        re.compile(
            r"(\S+) (\d+) (\d{4}\.\d{2}\.\d{2}) (\S+) (\w{3}) +(\d{1,2}) (\d{2}:\d{2}:\d{2}) "
            r"(\S+) (?:([^\s:\[]+)(?:\[(\d+)\])?: )?(.*)"
        ),
        _thunderbird,
        "thunderbird.log",
    ),
    LogFormat(
        "spark",
        "Spark",
        "spark-1.0.0",
        re.compile(r"(\d{2}/\d{2}/\d{2}) (\d{2}:\d{2}:\d{2}) ([A-Z]+) ([^:\s]+): ?(.*)"),
        _spark,
        "spark.log",
        JAVA_CONTINUATION,
    ),
    LogFormat(
        "zookeeper",
        "Zookeeper",
        "zookeeper-1.0.0",
        re.compile(
            r"(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2}),(\d{3}) - ([A-Z]+) +\[(.*):([^:@\[\]]+)@(\d+)\] - ?(.*)"
        ),
        _zookeeper,
        "zookeeper.log",
        JAVA_CONTINUATION,
    ),
    LogFormat(
        "hadoop",
        "Hadoop MapReduce",
        "hadoop-1.0.0",
        re.compile(r"(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2}),(\d{3}) ([A-Z]+) \[(.*?)\] ([^:\s]+): ?(.*)"),
        _hadoop,
        "hadoop.log",
        JAVA_CONTINUATION,
    ),
    LogFormat(
        "openstack",
        "OpenStack",
        "openstack-1.0.0",
        re.compile(
            r"(\S+) (\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2}\.\d{3}) (\d+) ([A-Z]+) (\S+) (?:\[(.*?)\] )?(.*)"
        ),
        _openstack,
        "openstack.log",
    ),
    LogFormat(
        "apache",
        "Apache error log",
        "apache-1.0.0",
        re.compile(r"\[(\w{3} \w{3} \d{2} \d{2}:\d{2}:\d{2} \d{4})\] \[(\w+)\] ?(.*)"),
        _apache,
        "apache.log",
    ),
    LogFormat(
        "hpc",
        "HPC cluster",
        "hpc-1.0.0",
        re.compile(r"(\d+) (\S+) (\S+) (\S+) (\d{9,11}) (-?\d+) (.*)"),
        _hpc,
        "hpc.log",
    ),
    LogFormat(
        "windows",
        "Windows CBS",
        "windows-1.0.0",
        re.compile(r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}), (\w+) +(\S+) +(.*)"),
        _windows,
        "windows.log",
    ),
)
BGL = LogFormat(
    "bgl", "BGL (Blue Gene/L supercomputer)", bgl.VERSION, re.compile(""), lambda m: {}, "BGL.log"
)
BY_KEY = {fmt.key: fmt for fmt in (BGL, *FORMATS)}
BY_VERSION = {fmt.version: fmt for fmt in FORMATS}
VERSIONS = frozenset(bgl.VERSIONS | set(BY_VERSION))


def family(version: str) -> str:
    """The format key of a parser version: BGL versions share one family."""
    if version in bgl.VERSIONS:
        return "bgl"
    if version in BY_VERSION:
        return BY_VERSION[version].key
    raise ValueError("Unsupported parser version.")


def from_bgl(record: bgl.BGLRecord) -> LogRecord:
    if record.error is not None:
        return LogRecord(record.line_number, record.byte_offset, record.raw, error=record.error)
    attributes = record.attributes or {}
    return LogRecord(
        record.line_number,
        record.byte_offset,
        record.raw,
        timestamp=record.timestamp,
        raw_timestamp=attributes["printed_timestamp"],
        label=record.label,
        host=record.host,
        service=attributes["component"],
        severity=attributes["level"],
        message=record.message,
        attributes=attributes,
    )


def is_continuation(record: LogRecord) -> bool:
    return bool(record.attributes and "continuation_of_line" in record.attributes)


def continued(record: LogRecord, text: str, previous: LogRecord) -> LogRecord:
    """A stack-trace line as its own event, dated and placed like the header line above it."""
    attributes = previous.attributes or {}
    return replace(
        record,
        timestamp=previous.timestamp,
        raw_timestamp=previous.raw_timestamp,
        host=previous.host,
        service=previous.service,
        severity=previous.severity,
        message=text.strip(),
        attributes={
            "format": attributes.get("format", ""),
            "timestamp_policy": attributes.get("timestamp_policy", ""),
            "continuation_of_line": attributes.get("continuation_of_line", str(previous.line_number)),
        },
    )


def parse_line(
    raw: bytes,
    line_number: int,
    byte_offset: int,
    version: str = bgl.VERSION,
    previous: LogRecord | None = None,
) -> LogRecord:
    """One physical line. ``previous`` is the record of the line above when that line was valid: it
    lets a format with continuation lines attach a stack-trace line to its header."""
    if version in bgl.VERSIONS:
        return from_bgl(bgl.parse_line(raw, line_number, byte_offset, version))
    fmt = BY_VERSION.get(version)
    if fmt is None:
        raise ValueError("Unsupported parser version.")
    if line_number < 1 or byte_offset < 0:
        raise ValueError("Invalid provenance.")
    if len(raw) > MAX_LINE_BYTES:
        raise ValueError("Log line exceeds the configured byte limit.")
    failed = LogRecord(line_number, byte_offset, raw)
    try:
        text = raw.decode("utf-8", errors="strict").rstrip("\r\n")
    except UnicodeDecodeError:
        return replace(failed, error="invalid_utf8")
    if "\r" in text:
        return replace(failed, error="invalid_line_break")
    match = fmt.pattern.fullmatch(text)
    if match is None:
        if (
            fmt.continuation is not None
            and previous is not None
            and previous.error is None
            and text.strip()
            and fmt.continuation.match(text)
        ):
            return continued(failed, text, previous)
        return replace(failed, error="invalid_format")
    try:
        fields = fmt.build(match)
    except (ValueError, OverflowError):
        return replace(failed, error="invalid_timestamp")
    if any(fields.get(name) and len(fields[name]) > limit for name, limit in LIMITS):
        return replace(failed, error="field_too_long")
    attributes = {
        "format": fmt.key,
        "timestamp_policy": "wall_clock_assumed_utc",
        **fields.pop("attributes", {}),
    }
    return LogRecord(line_number, byte_offset, raw, attributes=attributes, **fields)


def iter_records(
    stream: BinaryIO, *, first_line: int = 1, byte_offset: int = 0, version: str = bgl.VERSION
) -> Iterator[LogRecord]:
    """Bounded physical lines of one format; offsets are relative to the uncompressed member."""
    line, offset, previous = first_line, byte_offset, None
    while True:
        raw = stream.readline(MAX_LINE_BYTES + 1)
        if not raw:
            return
        record = parse_line(raw, line, offset, version, previous)
        previous = record if record.error is None else None
        yield record
        offset += len(raw)
        line += 1


def detect(lines: Iterable[bytes]) -> LogFormat | None:
    """The known format that parses most of the first non-empty lines (at least half), or None.

    Continuation lines count as parsed, but at least one line in twenty must be a header of the format."""
    sample = [raw for raw in lines if raw.strip()][:DETECT_SAMPLE]
    if not sample:
        return None
    best, best_share = None, 0.0
    for fmt in (BGL, *FORMATS):
        valid = headers = 0
        previous = None
        for number, raw in enumerate(sample, 1):
            record = parse_line(raw, number, 0, fmt.version, previous)
            previous = record if record.error is None else None
            valid += record.error is None
            headers += record.error is None and not is_continuation(record)
        share = valid / len(sample)
        if headers and headers * 20 >= len(sample) and share > best_share:
            best, best_share = fmt, share
    return best if best_share >= DETECT_MINIMUM else None
