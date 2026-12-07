from datetime import date
from pathlib import Path
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import collect


class CoronaTests(unittest.TestCase):
    config = next(
        source for source in collect.load_json(Path(__file__).parents[1] / "source.json", {})["additional_sources"]
        if source["issuer"] == "Corona"
    )
    start, end = date(2026, 10, 26), date(2026, 11, 1)

    def row(self, number, **overrides):
        return {
            "source_row_id": number, "permit_no": number,
            "issued": "2026-10-29T00:00:00.000", "status": "FINALED",
            "permittype": "SINGLE FAMILY NEW DETACHED", "permitsubtype": "NEW",
            "site_city": "CORONA", "site_addr": "10 Example Avenue",
            "description": "PLAN TYPE 1 * NEW SINGLE FAMILY DWELLING", "jobvalue": "300000",
            **overrides,
        }

    @patch("collect.socrata")
    def test_requires_new_dwelling_scope_across_counted_pages(self, soda):
        config = dict(self.config, page_size=1)
        house = self.row("B26-03110")
        accessory = self.row("B26-03112", description="NEW SINGLE FAMILY DWELLING FOUNDATION ONLY")
        soda.side_effect = [[{"n": "2"}], [house], [accessory], [{"n": "2"}]]
        rows = collect.pull(config, self.start, self.end, collect.source_timezone(config))
        self.assertEqual(set(rows), {"CA:CORONA:B26-03110"})
        record = rows["CA:CORONA:B26-03110"]
        self.assertEqual(record["issue_date"], "2026-10-29")
        self.assertEqual(record["source_status"], "FINALED")
        self.assertEqual(record["classification"], "SINGLE_FAMILY")
        self.assertEqual(parse_qs(urlparse(record["source_url"]).query),
                         {"$where": ["permit_no = 'B26-03110'"]})
        self.assertIn("site_city = 'CORONA'", soda.call_args_list[0].kwargs["$where"])

    @patch("collect.socrata")
    def test_rejects_duplicate_official_id_and_out_of_window_date(self, soda):
        row = self.row("B26-03110")
        for alternate in (dict(row, source_row_id="another row"),
                          self.row("B26-03112", issued="2026-11-02T00:00:00")):
            with self.subTest(alternate=alternate):
                soda.side_effect = [[{"n": "2"}], [row, alternate]]
                with self.assertRaisesRegex(RuntimeError, "did not reconcile"):
                    collect.read_corona(self.config, self.start, self.end)

    @patch("collect.socrata")
    def test_clean_zero_issue_window(self, soda):
        soda.side_effect = [[{"n": "0"}], [{"n": "0"}]]
        self.assertEqual(collect.read_corona(self.config, self.start, self.end), [])
