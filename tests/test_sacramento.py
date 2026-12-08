from datetime import date
from urllib.parse import parse_qs, urlsplit
from unittest import TestCase
from unittest.mock import patch

import collect


SACRAMENTO = {
    "state": "CA",
    "issuer": "Sacramento",
    "adapter": "sacramento_issued",
    "source_url": "https://example.test/FeatureServer/0",
    "attribution": "City-issued events",
    "id_field": "Application",
    "oid_field": "OBJECTID",
    "date_field": "Status_Date",
    "date_format": "%m/%d/%Y",
    "classification_fallback": "SINGLE_FAMILY",
    "where": "Rpt_Status = 'Issued'",
    "fields": {"address": "Address", "description": "Work_Desc",
               "units": "House_Count", "source_status": "Current_Status"},
}
RECORD = {
    "OBJECTID": 1,
    "Application": "RES-2623277",
    "Type": "Residential",
    "Category": "Single Family",
    "Sub_Type": "Production Permit",
    "Rpt_Status": "Issued",
    "Status_Date": "11/17/2026",
    "Current_Status": "Finaled",
    "House_Count": 1,
    "Address": "336 CAMBEROS CIR",
    "Work_Desc": "New, Plan Number Plan 4 4534, Single Family, 2 Story.",
}


class SacramentoTests(TestCase):
    @patch("collect.read_arcgis_rows")
    def test_issued_event_date_remains_independent_of_current_status(self, read):
        source = SACRAMENTO["source_url"]
        read.return_value = [
            (RECORD, source),
            ({**RECORD, "Application": "RES-2623278", "Status_Date": "10/01/2026"}, source),
            ({**RECORD, "Application": "RES-2623279",
              "Work_Desc": "New, Plan Number A, Single Family, foundation only."}, source),
        ]
        parsed = collect.pull(
            SACRAMENTO, date(2026, 10, 25), date(2026, 12, 8), collect.source_timezone(SACRAMENTO)
        )
        self.assertEqual(set(parsed), {"CA:SACRAMENTO:RES-2623277"})
        record = parsed["CA:SACRAMENTO:RES-2623277"]
        self.assertEqual((record["issue_date"], record["source_status"]), ("2026-11-17", "Finaled"))
        query = parse_qs(urlsplit(record["source_url"]).query)
        self.assertEqual(query["where"], ["Application = 'RES-2623277'"])
        self.assertIn("Rpt_Status", query["outFields"][0].split(","))
        self.assertIn("Status_Date LIKE '11/%/2026'", read.call_args.args[1])

    @patch("collect.read_arcgis_rows")
    def test_applied_event_cannot_be_promoted_to_issued(self, read):
        read.return_value = [({**RECORD, "Rpt_Status": "Applied"}, SACRAMENTO["source_url"])]
        with self.assertRaisesRegex(RuntimeError, "outside the issued production-home scope"):
            collect.pull(
                SACRAMENTO, date(2026, 10, 25), date(2026, 12, 8), collect.source_timezone(SACRAMENTO)
            )
