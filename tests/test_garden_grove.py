import csv
from datetime import date, datetime, timezone
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import collect
from garden_grove_annual import HEADERS, parse_report


def report(*rows):
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=HEADERS)
    writer.writeheader()
    for row in rows:
        writer.writerow({
            "ADDRESS": "10 Sample, Garden Grove CA 92840",
            "STATUS": "Issued",
            "WORK TYPE": "New Single Family Residence",
            "DESCRIPTION": "Construct (N) 2-story SFR.",
            **row,
        })
    return output.getvalue().encode()


class GardenGroveAnnualTests(unittest.TestCase):
    def test_issue_window_crosses_calendar_year_without_promoting_other_records(self):
        config = next(
            source for source in collect.load_json(Path(__file__).parents[1] / "source.json", {})["additional_sources"]
            if source["issuer"] == "Garden Grove"
        )
        prior = report({"PERMIT": "2025-00001", "ISSUED": "2025-12-31"})
        current = report(
            {"PERMIT": "2026-00001", "ISSUED": "2026-01-02", "STATUS": "Inspections",
             "WORK TYPE": "New Duplex", "DESCRIPTION": "Construct (N) Duplex."},
            {"PERMIT": "2026-00002", "ISSUED": "2026-01-02",
             "WORK TYPE": "New Multi-Family", "DESCRIPTION": "Construct new 20-unit four-building townhomes."},
            {"PERMIT": "2026-00003", "ISSUED": "2026-01-02",
             "WORK TYPE": "ADU: New Detached", "DESCRIPTION": "Construct new accessory dwelling unit."},
        )
        first = datetime(2026, 1, 3, 18, tzinfo=timezone.utc)
        later = datetime(2026, 1, 4, 18, tzinfo=timezone.utc)
        with TemporaryDirectory() as folder:
            root = Path(folder)
            data, public = root / "data", root / "public"
            with patch.object(collect, "request", side_effect=lambda url: io.BytesIO(
                prior if url.endswith("2025") else current
            )):
                good = collect.run(config, data, public, as_of=first.date(), timestamp=first)
                initial = json.loads((data / "permits.json").read_text(encoding="utf-8"))["permits"]
                repeat = collect.run(config, data, public, as_of=first.date(), timestamp=first)
            self.assertEqual(good, repeat)
            self.assertEqual([(r["permit_id"], r["issue_date"], r["classification"]) for r in initial], [
                ("2026-00001", "2026-01-02", "MULTIFAMILY"), ("2025-00001", "2025-12-31", "SINGLE_FAMILY"),
            ])
            self.assertTrue(initial[0]["source_url"].endswith("?search=2026-00001"))
            with patch.object(collect, "request", side_effect=OSError("report unavailable")):
                failed = collect.run(config, data, public, as_of=later.date(), timestamp=later)
            self.assertEqual(failed["status"], "failed")
            self.assertEqual(failed["last_successful_refresh"], good["last_successful_refresh"])
            self.assertEqual(json.loads((data / "permits.json").read_text(encoding="utf-8"))["permits"], initial)

    def test_duplicate_official_id_and_out_of_year_date_fail(self):
        row = {"PERMIT": "2026-00001", "ISSUED": "2026-01-02"}
        with self.assertRaisesRegex(RuntimeError, "reconcile IDs and dates"):
            list(parse_report(report(row, row), 2026))
        with self.assertRaisesRegex(RuntimeError, "reconcile IDs and dates"):
            list(parse_report(report(row), 2025))
