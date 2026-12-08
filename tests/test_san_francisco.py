from datetime import date
from pathlib import Path
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import collect


class SanFranciscoTests(unittest.TestCase):
    config = next(
        source for source in collect.load_json(Path(__file__).parents[1] / "source.json", {})["additional_sources"]
        if source["issuer"] == "San Francisco"
    )

    def row(self, number, day, use, description, **overrides):
        return {
            "source_row_id": number, "permit_number": number,
            "issued_date": f"2026-11-{day}T00:00:00", "status": "issued",
            "permit_type": "1", "permit_type_definition": "new construction",
            "primary_address_flag": "Y", "proposed_use": use, "description": description,
            "street_number": "10", "street_name": "Test", "street_suffix": "ST",
            "proposed_units": "168" if use == "apartments" else "0",
            **overrides,
        }

    @patch("collect.socrata")
    def test_official_dates_and_primary_use_across_pages(self, soda):
        config = dict(self.config, page_size=2)
        rows = [
            self.row("202010287628", "06", "apartments", "To erect 9 stories with 168 residential units."),
            self.row("202509044606", "10", "1 family dwelling", "Construction of a detached ADU."),
            self.row("202511240261", "30", "office", "To erect 4 stories, 1 basement, philanthropic facility."),
            self.row("202511260520", "24", "office", "To build a facility foundation only."),
        ]
        soda.side_effect = [[{"n": "4"}], rows[:2], rows[2:], [{"n": "4"}]]
        out = collect.pull(config, date(2026, 11, 6), date(2026, 12, 5), collect.source_timezone(config))
        self.assertEqual({p["permit_id"]: (p["issue_date"], p["classification"]) for p in out.values()}, {
            "202010287628": ("2026-11-06", "MULTIFAMILY"),
            "202511240261": ("2026-11-30", "COMMERCIAL"),
        })
        apartments = out["CA:SAN FRANCISCO:202010287628"]
        self.assertEqual((apartments["units"], apartments["address"]), (168, "10 Test ST"))
        self.assertEqual(parse_qs(urlparse(apartments["source_url"]).query)["$where"],
                         ["permit_number = '202010287628'"])
        self.assertIn("primary_address_flag = 'Y'", soda.call_args_list[0].kwargs["$where"])

    @patch("collect.socrata")
    def test_duplicate_official_identity_on_distinct_rows_fails(self, soda):
        row = self.row("202511240261", "30", "office", "To erect an office building.")
        soda.side_effect = [[{"n": "2"}], [row, dict(row, source_row_id="second-row")]]
        with self.assertRaisesRegex(RuntimeError, "did not reconcile"):
            collect.read_san_francisco(self.config, date(2026, 11, 6), date(2026, 12, 5))
