"""Incident grouping: a transparent rule that joins anomalies happening together, and explains itself."""

from datetime import datetime, timedelta, timezone
import re
import unittest

from app import create_app
from app.services import incidents

T0 = datetime(2005, 6, 5, 8, 0, tzinfo=timezone.utc)


def anomaly(n, minute, host="R02", service=None, severity="High", length=5, **extra):
    start = T0 + timedelta(minutes=minute)
    return dict(
        id=f"DB-{n}",
        start=start,
        end=start + timedelta(minutes=length),
        host=host,
        service=service,
        severity=severity,
        detector="host-window-rule",
        detector_id="1",
        score=None,
        evidence=extra.pop("evidence", {}),
        statuses=extra.pop("statuses", []),
        message="",
        **extra,
    )


class GroupingTests(unittest.TestCase):
    def test_overlapping_windows_on_different_hosts_are_one_incident(self):
        grouped = incidents.group([anomaly(1, 0, "R02"), anomaly(2, 0, "R17"), anomaly(3, 5, "R33")])
        self.assertEqual(len(grouped), 1)
        self.assertEqual(grouped[0]["count"], 3)
        self.assertEqual(grouped[0]["reasons"], ["Overlapping or adjacent time windows"])
        self.assertEqual({h for h, _ in grouped[0]["hosts"]}, {"R02", "R17", "R33"})

    def test_same_host_joins_across_a_short_gap_other_hosts_do_not(self):
        grouped = incidents.group([anomaly(1, 0, "R02"), anomaly(2, 12, "R02"), anomaly(3, 30, "R17")])
        self.assertEqual([i["count"] for i in grouped], [2, 1])
        self.assertEqual(grouped[0]["reasons"], ["Same host, at most 10 minutes apart"])
        self.assertEqual(grouped[1]["reasons"], ["Single anomaly"])

    def test_same_component_joins_point_events(self):
        grouped = incidents.group(
            [anomaly(1, 0, "a", "kernel", length=0), anomaly(2, 4, "b", "kernel", length=0)]
        )
        self.assertEqual(len(grouped), 1)
        self.assertEqual(grouped[0]["reasons"], ["Same component, at most 10 minutes apart"])

    def test_dense_chains_are_cut_at_sixty_minutes(self):
        chain = [anomaly(n, 5 * n) for n in range(30)]  # adjacent windows for 150 minutes
        grouped = incidents.group(chain)
        self.assertGreater(len(grouped), 1)
        for incident in grouped:
            self.assertLessEqual(incident["end"] - incident["start"], incidents.MAX_SPAN)
        self.assertEqual(sum(i["count"] for i in grouped), 30)

    def test_incident_takes_its_worst_severity_and_first_anomaly_identity(self):
        grouped = incidents.group(
            [
                anomaly(7, 0, severity="Medium"),
                anomaly(5, 1, severity="Critical"),
                anomaly(9, 2, severity="Low"),
            ]
        )
        self.assertEqual(grouped[0]["id"], "INC-DB-7")
        self.assertEqual((grouped[0]["severity"], grouped[0]["symbol"]), ("Critical", "◆"))
        self.assertEqual(grouped[0]["lead"]["id"], "DB-5")

    def test_status_follows_the_alerts(self):
        self.assertEqual(incidents.status_of([]), "new")
        self.assertEqual(incidents.status_of(["resolved", "investigating"]), "open")
        self.assertEqual(incidents.status_of(["resolved", "resolved"]), "resolved")

    def test_listing_orders_by_attention_priority_then_recency_and_filters_status(self):
        grouped = incidents.group(
            [
                anomaly(1, 0, "a", severity="Critical", statuses=["resolved"]),
                anomaly(2, 100, "b", severity="Medium"),
                anomaly(3, 200, "c", severity="High", statuses=["open"]),
                anomaly(4, 300, "d", severity="Medium"),
            ]
        )
        listing = incidents.summarize(grouped, [])
        self.assertEqual(
            [i["id"] for i in listing["shown"]], ["INC-DB-3", "INC-DB-4", "INC-DB-2", "INC-DB-1"]
        )
        self.assertEqual([i["number"] for i in listing["shown"]], [1, 2, 3, 4])
        self.assertEqual(listing["open"], 3)
        self.assertEqual(
            {s["value"]: s["count"] for s in listing["status_counts"]}, {"new": 2, "open": 1, "resolved": 1}
        )
        resolved = incidents.summarize(incidents.group([anomaly(1, 0, statuses=["resolved"])]), ["resolved"])
        self.assertEqual(resolved["total"], 1)
        self.assertEqual(incidents.summarize(grouped, ["resolved"])["total"], 1)


class ExplanationTests(unittest.TestCase):
    def test_rule_window_restates_count_threshold_and_training_mean(self):
        record = anomaly(
            1,
            0,
            evidence={
                "observed_event_count": 41,
                "threshold": 10,
                "comparison": ">",
                "reference": {"mean_event_count": 2.25, "threshold": 10},
            },
            window_minutes=5,
        )
        self.assertEqual(
            incidents.explain(record),
            [
                ("{0} logged {1} events in {2} minutes; the threshold is {3}.", ("R02", "41", "5", "10")),
                ("Training windows averaged {0} events.", ("2.25",)),
            ],
        )
        self.assertEqual(
            incidents.title(record, incidents.Counter({"R02": 1})),
            ("Event surge on {0}", (("{0}", ("R02",)),)),
        )

    def test_isolation_forest_states_score_threshold_and_rank(self):
        record = anomaly(
            1,
            0,
            evidence={"observed_event_count": 3, "threshold": -0.1, "comparison": "<"},
            more_unusual_than=98,
        )
        record["score"] = -0.25
        why = incidents.explain(record)
        self.assertEqual(why[0][1], ("R02", "-0.25", "-0.10", "3"))
        self.assertEqual(why[1], ("More unusual than {0}% of the windows scored in this run.", (98,)))
        self.assertEqual(
            incidents.title(record, incidents.Counter({"a": 1, "b": 2})),
            ("Unusual log pattern on {0}", (("{0} hosts", (2,)),)),
        )

    def test_fixtures_and_unknown_evidence_fall_back_honestly(self):
        fixture = anomaly(1, 0, evidence={"actual": "42 errors / min", "typical": "3 errors / min"})
        self.assertEqual(
            incidents.explain(fixture),
            [("Observed {0}; typical {1}.", ("42 errors / min", "3 errors / min"))],
        )
        self.assertEqual(
            incidents.explain(anomaly(2, 0)), [("{0} flagged this anomaly.", ("host-window-rule",))]
        )


class GeometryTests(unittest.TestCase):
    def test_labels_and_selection_stay_inside_the_query_range(self):
        listing = incidents.summarize(incidents.group([anomaly(1, 0, length=0), anomaly(2, 50, "x")]), [])
        start, end = T0, T0 + timedelta(minutes=52)
        incidents.decorate(listing["shown"], start, end, "utc")
        point, window = sorted(listing["shown"], key=lambda i: i["start"])
        self.assertEqual(
            (point["selection_start"], point["selection_end"]),
            ("2005-06-05T08:00:00Z", "2005-06-05T08:00:01Z"),
        )
        self.assertEqual(window["selection_end"], "2005-06-05T08:52:00Z")  # clipped to the range end
        self.assertEqual(window["time_label"], "05/06 08:50–08:55")
        self.assertEqual(point["log_start"], "2005-06-05T07:55:00Z")

    def test_chart_points_markers_and_bands(self):
        cells = [
            dict(count=0, priority=0, start="", end=""),
            dict(count=4, priority=3, start="", end=""),
            dict(count=2, priority=4, start="", end=""),
            dict(count=0, priority=0, start="", end=""),
        ]
        listing = incidents.summarize(incidents.group([anomaly(1, 15)]), [])
        chart = incidents.chart(cells, listing["shown"], T0, T0 + timedelta(minutes=60), [10, 20, 0, 5])
        self.assertEqual(len(chart["points"].split()), 4)
        self.assertEqual([b["shape"] for b in chart["bins"]], [None, "triangle", "diamond", None])
        self.assertEqual(chart["bins"][1]["y"], 90.0)
        self.assertEqual(chart["bands"], [dict(number=1, left=25.0, width=8.333)])
        self.assertEqual(chart["volume"]["maximum"], 20)
        self.assertIsNone(incidents.chart(cells, [], T0, T0 + timedelta(hours=1), [0, 0, 0, 0])["volume"])


class PageTests(unittest.TestCase):
    def setUp(self):
        self.client = create_app({"TESTING": True}).test_client()

    def test_demo_page_lists_incidents_with_a_rail_and_an_accessible_chart(self):
        html = self.client.get("/?source=demo").get_data(as_text=True)
        self.assertEqual(html.count("data-incident-toggle"), 6)
        self.assertIn('aria-controls="detail-INC-LS-1042"', html)
        self.assertIn('name="incident_status"', html)
        self.assertIn('form="filters" name="severity"', html)
        self.assertIn("6 incidents in this scope.", html)
        self.assertRegex(html, r'class="trend-marker marker-diamond"[^>]*>◆')
        self.assertIn('id="detector-lanes"', html)  # the lanes remain, collapsed

    def test_status_filter_and_its_validation(self):
        data = self.client.get("/api/v1/investigation?source=demo&incident_status=resolved").get_json()
        self.assertEqual(data["incident_count"], 0)
        self.assertEqual(data["state"]["incident_status"], ["resolved"])
        self.assertIn("No incidents match these filters.", data["html"])
        self.assertNotIn("incidents", data)  # rendered server-side only
        bad = self.client.get("/api/v1/investigation?source=demo&incident_status=closed")
        self.assertEqual(bad.status_code, 400)

    def test_incident_link_selects_its_interval(self):
        html = self.client.get("/?source=demo").get_data(as_text=True)
        link = re.search(r'href="([^"]*selection_start=[^"]*#events-title)"', html)
        self.assertIsNotNone(link)


if __name__ == "__main__":
    unittest.main()
