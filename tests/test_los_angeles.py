from datetime import date
from pathlib import Path
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import collect


class LosAngelesTests(unittest.TestCase):
    config = collect.load_json(Path(__file__).parents[1] / "source.json", {})["additional_sources"][0]
    start, end = date(2026, 11, 16), date(2026, 11, 22)

    def row(self, n, use, work):
        return {
            "source_row_id": f"row-{n}",
            "permit_nbr": f"25010-10000-{n:05}",
            "permit_type": "Bldg-New",
            "use_desc": use,
            "work_desc": work,
            "issue_date": "2026-11-18T00:00:00",
            "status_desc": "Issued",
            "valuation": "650000",
        }

    @patch("collect.socrata")
    def test_counted_pages_civil_date_and_primary_work_only(self, soda):
        config = dict(self.config, page_size=2)
        records = [
            self.row(1, "Apartment", "EPLANNEW 4 STORY 44 UNITS APARTMENT"),
            self.row(2, "Dwelling - Single Family", "Permit for a new site wall only"),
            self.row(3, "Office", "New commercial building, foundation only"),
        ]
        soda.side_effect = [[{"n": "3"}], records[:2], records[2:], [{"n": "3"}]]
        out = collect.pull(config, self.start, self.end, collect.source_timezone(config))
        key = "CA:LOS ANGELES:25010-10000-00001"
        self.assertEqual(list(out), [key])
        self.assertEqual(out[key]["issue_date"], "2026-11-18")
        self.assertEqual(out[key]["classification"], "MULTIFAMILY")
        self.assertIsNone(out[key]["address"])
        self.assertEqual(
            parse_qs(urlparse(out[key]["source_url"]).query)["$where"],
            ["permit_nbr = '25010-10000-00001'"],
        )
        where = soda.call_args_list[0].kwargs["$where"]
        self.assertIn("issue_date >= '2026-11-16T00:00:00'", where)
        self.assertIn("issue_date < '2026-11-23T00:00:00'", where)
        self.assertEqual(soda.call_args_list[2].kwargs["$offset"], 2)

    @patch("collect.socrata")
    def test_incomplete_repeat_or_count_drift_fails(self, soda):
        config = dict(self.config, page_size=1)
        row = self.row(1, "Office", "New office building")
        cases = [
            ([[]], "return a collection count"),
            ([[{"n": "2"}], []], "unexpected length"),
            ([[{"n": "2"}], [row], [row]], "repeated row"),
            ([[{"n": "1"}], [row], [{"n": "2"}]], "count changed"),
        ]
        for responses, expected in cases:
            with self.subTest(expected=expected):
                soda.side_effect = responses
                with self.assertRaisesRegex(RuntimeError, expected):
                    collect.read_los_angeles(config, self.start, self.end)

    def test_issue_timestamp_must_be_floating(self):
        with self.assertRaisesRegex(ValueError, "unzoned civil timestamp"):
            collect.official_date("2026-11-18T00:00:00Z", self.config, collect.source_timezone(self.config))
