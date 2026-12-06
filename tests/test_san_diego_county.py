from datetime import date
from pathlib import Path
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import collect


class SanDiegoCountyTests(unittest.TestCase):
    config = next(
        config for config in collect.configured_sources(
            collect.load_json(Path(__file__).parents[1] / "source.json", {})
        )
        if config["issuer"] == "San Diego County"
    )
    start = date(2026, 11, 6)
    end = date(2026, 12, 5)

    def row(self, number, issued, description, **overrides):
        return {
            **collect.SAN_DIEGO_COUNTY_SCOPE,
            "source_row_id": f"row-{number}",
            "record_id": number,
            "issued_date": f"{issued}T00:00:00",
            "open_date": "2025-09-15T00:00:00",
            "record_status": "Issued",
            "street_address": "123 Test RD",
            "city": "LAKESIDE",
            "contractor_name": "Test Builder",
            "valuation": "200000",
            "use": f"Foundation: SLAB\nDescription of Work: {description}\n\nLater plan check note",
            **overrides,
        }

    def pull(self, config):
        return collect.pull(config, self.start, self.end, collect.source_timezone(config))

    @patch("collect.socrata")
    def test_counted_pages_keep_only_new_primary_single_family(self, soda):
        config = dict(self.config, page_size=2)
        rows = [
            self.row("PDS2025-RESPRI-000222", "2026-11-20", "2578 SQFT 2 STORY SFD, ATTACHED GARAGE"),
            self.row("PDS2026-RESPRI-000009", "2026-11-10", "240 SQFT TINY HOME ON WHEELS, 100 AMP"),
            self.row("PDS2025-RESPRI-000337", "2026-12-03",
                     "2516 SQFT SFD, ATTACHED GARAGE, DETACHED ADU", city="VALLEY CENTER"),
            self.row("PDS2026-RESPRI-000099", "2026-11-25", "DETACHED ADU FOR EXISTING SFD"),
            self.row("PDS2026-RESPRI-000100", "2026-11-25", "SFD FACADE REPAIRS ONLY"),
            self.row("PDS2026-RESPRI-000101", "2026-11-25", "NEW SFD, PERMIT LIMITED TO FOUNDATION"),
        ]
        soda.side_effect = [[{"n": "6"}], rows[:2], rows[2:4], rows[4:], [{"n": "6"}]]

        output = self.pull(config)
        collect.check_controls(config, output, self.start, self.end)
        self.assertEqual(set(output), {
            "CA:SAN DIEGO COUNTY:PDS2025-RESPRI-000222",
            "CA:SAN DIEGO COUNTY:PDS2025-RESPRI-000337",
        })
        self.assertEqual([call.kwargs["$offset"] for call in soda.call_args_list[1:4]], [0, 2, 4])
        self.assertEqual(soda.call_args_list[1].kwargs["$order"], "record_id ASC, :id ASC")
        self.assertEqual(soda.call_args_list[0].kwargs["$where"], soda.call_args_list[-1].kwargs["$where"])
        self.assertIn("record_subtype = 'PC-Permit'", soda.call_args_list[0].kwargs["$where"])
        self.assertIn("issued_date < '2026-12-06T00:00:00'", soda.call_args_list[0].kwargs["$where"])
        self.assertNotIn("open_date", soda.call_args_list[1].kwargs["$select"])
        self.assertNotIn("contractor_phone", soda.call_args_list[1].kwargs["$select"])
        permit = output["CA:SAN DIEGO COUNTY:PDS2025-RESPRI-000337"]
        self.assertEqual((permit["issue_date"], permit["city"], permit["county"], permit["contractor"]),
                         ("2026-12-03", "VALLEY CENTER", "San Diego", "Test Builder"))
        self.assertEqual(permit["description"], "2516 SQFT SFD, ATTACHED GARAGE, DETACHED ADU")
        self.assertIsNone(permit["units"])
        self.assertEqual(parse_qs(urlparse(permit["source_url"]).query)["$where"],
                         ["record_id = 'PDS2025-RESPRI-000337'"])

    @patch("collect.socrata")
    def test_rejects_rows_that_fail_collection_reconciliation(self, soda):
        row = self.row("PDS2025-RESPRI-000222", "2026-11-20", "2578 SQFT SFD")
        cases = [
            ([[{"n": "2"}], [row, row]], "repeated row"),
            ([[{"n": "2"}], [row, {**row, "source_row_id": "other"}]], "permit ID"),
            ([[{"n": "1"}], [row], [{"n": "2"}]], "count changed during pagination"),
            ([[{"n": "1"}], [{**row, "issued_date": "2026-12-06T00:00:00"}]], "civil window"),
            ([[{"n": "1"}], [{**row, "record_subtype": "Grading"}]], "primary residential scope"),
        ]
        for responses, error in cases:
            with self.subTest(error=error):
                soda.side_effect = responses
                with self.assertRaisesRegex(RuntimeError, error):
                    self.pull(self.config)

    @patch("collect.socrata")
    def test_official_issuance_survives_status_revision_and_repeat(self, soda):
        row = self.row("PDS2025-RESPRI-000222", "2026-11-20", "2578 SQFT SFD")
        soda.side_effect = [
            [{"n": "1"}], [row], [{"n": "1"}],
            [{"n": "1"}], [dict(row, record_status="Completed")], [{"n": "1"}],
        ]
        issued = self.pull(self.config)
        completed = self.pull(self.config)
        retained = collect.merge_history({}, issued, "2026-11-20T23:00:00+00:00")
        retained = collect.merge_history(retained, completed, "2026-12-03T23:00:00+00:00")
        retained = collect.merge_history(retained, completed, "2026-12-05T23:00:00+00:00")
        permit = retained["CA:SAN DIEGO COUNTY:PDS2025-RESPRI-000222"]
        self.assertEqual(permit["issue_date"], "2026-11-20")
        self.assertEqual(permit["revisions"], [{
            "observed_at": "2026-12-03T23:00:00+00:00",
            "fields": {"source_status": {"previous_value": "Issued", "new_value": "Completed"}},
        }])


if __name__ == "__main__":
    unittest.main()
