"""Known Loghub formats: each header layout parses to one record shape, and detection never guesses."""

from datetime import datetime, timezone
import unittest

from app.parsers import bgl
from app.parsers.formats import BY_KEY, FORMATS, VERSIONS, detect, family, iter_records, parse_line

# One real line per format, from the public Loghub 2k samples (github.com/logpai/loghub).
SAMPLES = {
    "bgl": b"- 1117838570 2005.06.03 R02-M1-N0-C:J12-U11 2005-06-03-15.42.50.675872 R02-M1-N0-C:J12-U11 "
    b"RAS KERNEL INFO instruction cache parity error corrected\n",
    "hdfs": b"081109 204005 35 INFO dfs.FSNamesystem: BLOCK* NameSystem.addStoredBlock: blockMap updated: "
    b"10.251.73.220:50010 is added to blk_7128370237687728475 size 67108864\n",
    "thunderbird": b"- 1131566461 2005.11.09 dn228 Nov 9 12:01:01 dn228/dn228 crond(pam_unix)[2915]: "
    b"session closed for user root\n",
    "spark": b"17/06/09 20:10:40 INFO spark.SecurityManager: Changing view acls to: yarn,curi\n",
    "zookeeper": b"2015-07-29 19:04:12,394 - INFO  [/10.10.34.11:3888:QuorumCnxManager$Listener@493] - "
    b"Received connection request /10.10.34.11:45307\n",
    "hadoop": b"2015-10-18 18:01:47,978 INFO [main] org.apache.hadoop.mapreduce.v2.app.MRAppMaster: "
    b"Created MRAppMaster for application appattempt_1445144423722_0020_000001\n",
    "openstack": b"nova-api.log.1.2017-05-16_13:53:08 2017-05-16 00:00:00.008 25746 INFO "
    b"nova.osapi_compute.wsgi.server [req-38101a0b-2096-447d-96ea-a692162415ae - - - - -] 10.11.10.1 "
    b'"GET /v2/54fadb412c4e40cdbaed9335e4c35a9e/servers/detail HTTP/1.1" status: 200 len: 1893 time: 0.2477829\n',
    "apache": b"[Sun Dec 04 04:47:44 2005] [error] mod_jk child workerEnv in error state 6\n",
    "hpc": b"134681 node-246 unix.hw state_change.unavailable 1077804742 1 Component State Change: "
    b"Component \\042alt0\\042 is in the unavailable state (HWID=3180)\n",
    "windows": b"2016-09-28 04:30:30, Info                  CBS    Loaded Servicing Stack v6.1.7601.23505\n",
}


def utc(*parts):
    return datetime(*parts, tzinfo=timezone.utc)


class LogFormatTests(unittest.TestCase):
    def parse(self, key, raw=None):
        return parse_line(raw or SAMPLES[key], 1, 0, BY_KEY[key].version)

    def test_every_format_has_a_sample_that_parses_and_is_recognised(self):
        self.assertEqual(set(SAMPLES), set(BY_KEY))
        for key, raw in SAMPLES.items():
            with self.subTest(format=key):
                record = self.parse(key)
                self.assertIsNone(record.error)
                self.assertIsNotNone(record.timestamp)
                self.assertTrue(record.host)
                self.assertEqual(detect([raw] * 5), BY_KEY[key])

    def test_fields_of_each_format(self):
        hdfs = self.parse("hdfs")
        self.assertEqual(
            (hdfs.timestamp, hdfs.severity, hdfs.service),
            (utc(2008, 11, 9, 20, 40, 5), "INFO", "dfs.FSNamesystem"),
        )
        self.assertEqual(hdfs.host, "10.251.73.220")  # no host field: the first IPv4 address
        self.assertIsNone(hdfs.label)
        thunderbird = self.parse("thunderbird")
        self.assertEqual(
            (thunderbird.host, thunderbird.label, thunderbird.service), ("dn228", "-", "crond(pam_unix)")
        )
        self.assertEqual(
            thunderbird.timestamp, utc(2005, 11, 9, 20, 1, 1)
        )  # the epoch, not the printed clock
        self.assertEqual(thunderbird.attributes["timestamp_policy"], "epoch_seconds_utc")
        spark = self.parse("spark")
        self.assertEqual(
            (spark.host, spark.timestamp), ("spark.SecurityManager", utc(2017, 6, 9, 20, 10, 40))
        )
        self.assertEqual(spark.attributes["timestamp_policy"], "wall_clock_assumed_utc")
        zookeeper = self.parse("zookeeper")
        self.assertEqual((zookeeper.host, zookeeper.service), ("10.10.34.11", "QuorumCnxManager$Listener"))
        self.assertEqual(zookeeper.timestamp, utc(2015, 7, 29, 19, 4, 12, 394000))
        self.assertEqual(self.parse("hadoop").attributes["process"], "main")
        self.assertEqual(self.parse("openstack").host, "10.11.10.1")
        apache = self.parse("apache")
        self.assertEqual((apache.severity, apache.host), ("ERROR", "apache"))
        hpc = self.parse("hpc")
        self.assertEqual((hpc.host, hpc.service, hpc.severity), ("node-246", "unix.hw", None))
        self.assertEqual(self.parse("windows").severity, "INFO")

    def test_warn_is_written_warning_like_bgl(self):
        raw = b"081109 203807 222 WARN dfs.DataNode$PacketResponder: PacketResponder 0 terminating\n"
        self.assertEqual(self.parse("hdfs", raw).severity, "WARNING")

    def test_bgl_records_keep_their_historical_fields(self):
        record = self.parse("bgl")
        legacy = bgl.parse_line(SAMPLES["bgl"], 1, 0)
        self.assertEqual(record.timestamp, legacy.timestamp)
        self.assertEqual(record.raw_timestamp, legacy.attributes["printed_timestamp"])
        self.assertEqual((record.service, record.severity), ("KERNEL", "INFO"))
        self.assertEqual(record.attributes, legacy.attributes)

    def test_invalid_lines_report_why(self):
        version = BY_KEY["hdfs"].version
        self.assertEqual(parse_line(b"not a log line\n", 1, 0, version).error, "invalid_format")
        self.assertEqual(
            parse_line(b"081399 203615 1 INFO a.B: bad month\n", 1, 0, version).error, "invalid_timestamp"
        )
        self.assertEqual(parse_line(b"\xff\xfe\n", 1, 0, version).error, "invalid_utf8")
        self.assertEqual(
            parse_line(b"081109 203615 1 INFO a.B: x\ry\n", 1, 0, version).error, "invalid_line_break"
        )
        long_host = b"- 1131566461 2005.11.09 " + b"h" * 200 + b" Nov 9 12:01:01 x/x crond[1]: m\n"
        self.assertEqual(parse_line(long_host, 1, 0, BY_KEY["thunderbird"].version).error, "field_too_long")
        with self.assertRaises(ValueError):
            parse_line(SAMPLES["hdfs"], 1, 0, "unknown-9.9.9")

    def test_detection_needs_half_of_the_sample_and_never_guesses(self):
        self.assertIsNone(detect([]))
        self.assertIsNone(
            detect([b"Jun 14 15:16:01 combo sshd(pam_unix)[19939]: check pass\n"] * 10)
        )  # Linux syslog
        self.assertIsNone(detect([b"plain text\n"] * 3 + [SAMPLES["spark"]]))
        self.assertEqual(detect([b"plain text\n", SAMPLES["spark"]]), BY_KEY["spark"])
        self.assertEqual(detect([b"\n", b"  \n", SAMPLES["apache"]]), BY_KEY["apache"])  # blank lines ignored

    def test_versions_and_families(self):
        self.assertEqual(len({fmt.version for fmt in FORMATS}), len(FORMATS))
        self.assertEqual(family(bgl.VERSION), "bgl")
        self.assertEqual(family(bgl.LEGACY_VERSION), "bgl")
        self.assertEqual(family("hdfs-1.0.0"), "hdfs")
        self.assertIn("windows-1.0.0", VERSIONS)
        with self.assertRaises(ValueError):
            family("hdfs-0.0.0")

    def test_iter_records_keeps_line_numbers_and_offsets(self):
        import io

        data = SAMPLES["spark"] + b"broken\n" + SAMPLES["spark"]
        records = list(iter_records(io.BytesIO(data), version=BY_KEY["spark"].version))
        self.assertEqual([r.line_number for r in records], [1, 2, 3])
        self.assertEqual(
            [r.byte_offset for r in records], [0, len(SAMPLES["spark"]), len(SAMPLES["spark"]) + 7]
        )
        self.assertEqual([r.error for r in records], [None, "invalid_format", None])


HADOOP_TRACE = (
    b"2015-10-18 18:10:55,202 WARN [LeaseRenewer:msrabi@msra-sa-41:9000] org.apache.hadoop.hdfs.LeaseRenewer: "
    b"Failed to renew lease\n"
    b"java.net.NoRouteToHostException: No route to host: no further information\n"
    b"\tat sun.nio.ch.SocketChannelImpl.checkConnect(Native Method)\n"
    b"Caused by: java.net.ConnectException: Connection refused\n"
    b"\t... 12 more\n"
    b"2015-10-18 18:10:56,000 INFO [main] org.apache.hadoop.mapred.Task: Task done\n"
)


class ContinuationTests(unittest.TestCase):
    def records(self, data, key="hadoop"):
        import io

        return list(iter_records(io.BytesIO(data), version=BY_KEY[key].version))

    def test_stack_trace_lines_become_events_of_their_header(self):
        from app.parsers.formats import is_continuation

        records = self.records(HADOOP_TRACE)
        self.assertEqual([r.error for r in records], [None] * 6)
        header, *trace, after = records
        self.assertEqual([is_continuation(r) for r in records], [False, True, True, True, True, False])
        for line in trace:
            self.assertEqual(
                (line.timestamp, line.host, line.service, line.severity),
                (header.timestamp, header.host, header.service, header.severity),
            )
            self.assertEqual(line.attributes["continuation_of_line"], "1")  # chains point at the header
        self.assertEqual(trace[1].message, "at sun.nio.ch.SocketChannelImpl.checkConnect(Native Method)")
        self.assertIsNone(trace[0].label)

    def test_a_continuation_needs_a_valid_line_above_and_a_java_format(self):
        trace = b"\tat sun.nio.ch.SocketChannelImpl.checkConnect(Native Method)\n"
        self.assertEqual(self.records(trace)[0].error, "invalid_format")  # no header above
        self.assertEqual(self.records(b"garbage line\n" + trace)[1].error, "invalid_format")
        hdfs_header = b"081109 203615 148 INFO dfs.DataNode$PacketResponder: PacketResponder 1 terminating\n"
        self.assertEqual(
            self.records(hdfs_header + trace, "hdfs")[1].error, "invalid_format"
        )  # HDFS has none

    def test_detection_accepts_trace_heavy_files_but_needs_headers(self):
        heavy = [HADOOP_TRACE.splitlines(keepends=True)[0]] + [b"\tat a.b.C.d(C.java:1)\n"] * 18
        self.assertEqual(detect(heavy), BY_KEY["hadoop"])
        self.assertIsNone(detect([b"\tat a.b.C.d(C.java:1)\n"] * 30))  # traces alone prove nothing
        lone = [HADOOP_TRACE.splitlines(keepends=True)[0]] + [b"\tat a.b.C.d(C.java:1)\n"] * 40
        self.assertIsNone(detect(lone))  # one header in 41 lines is too little evidence

    def test_an_import_batch_never_ends_inside_a_stack_trace(self):
        import io
        from types import SimpleNamespace

        from app.services.bgl_ingestion import read_batch

        stream = io.BytesIO(HADOOP_TRACE)
        artifact = SimpleNamespace(checkpoint_line=0, checkpoint_byte=0)
        first = read_batch(stream, artifact, 2, BY_KEY["hadoop"].version)
        self.assertEqual([r.line_number for r in first], [1, 2, 3, 4, 5])  # the trace finishes the batch
        artifact = SimpleNamespace(
            checkpoint_line=5, checkpoint_byte=first[-1].byte_offset + len(first[-1].raw)
        )
        second = read_batch(stream, artifact, 2, BY_KEY["hadoop"].version)
        self.assertEqual([(r.line_number, r.error) for r in second], [(6, None)])


if __name__ == "__main__":
    unittest.main()
