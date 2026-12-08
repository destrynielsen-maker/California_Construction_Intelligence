import csv
from datetime import date
from io import BytesIO, StringIO
import json
import unittest
from unittest.mock import Mock

from san_jose_public import HEADERS, read_rows, read_verified_detail


def sample(**fields):
    return {
        **{name: "" for name in HEADERS},
        "gx_location": "1074 Petroni Wy, San Jose CA 95120",
        "FOLDERNUMBER": "2026-138379-RS",
        "FOLDERDESC": "1 & 2 Family Detached Dwellings",
        "SUBTYPEDESCRIPTION": "Single-Family",
        "WORKDESCRIPTION": "New Construction",
        "ISSUEDATE": "11/16/2026 12:00:00 AM",
        "DWELLINGUNITS": "1",
        "FOLDERRSN": "2206900",
        **fields,
    }


def export(*rows):
    out = StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=HEADERS)
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode()


def permit_detail(issue_date="11/16/2026", property_code="10"):
    payload = {
        "status": "success",
        "data": {"total": 1, "records": {
            "permitNumber": "2026-138379 RS",
            "folder": {"rsn": "2206900", "issueDate": issue_date,
                       "description": "Build a new detached residence."},
            "property": {"code": property_code, "address": {
                "city": "San Jose", "state": "CA", "houseNumber": 1074,
            }},
            "validFolder": {"description": "1 & 2 Family Detached Dwellings", "groupDescription": "Building"},
            "validSub": {"description": "Single-Family"},
            "validWork": {"description": "New Construction"},
            "validStatus": {"description": "Under Inspection"},
        }},
    }
    return BytesIO(json.dumps(payload).encode())


class SanJosePublicTests(unittest.TestCase):
    def test_snapshot_count_and_ids_reconcile_without_silently_using_partial_data(self):
        reports = export(sample(), sample(FOLDERNUMBER="2026-138380-RS", FOLDERRSN="2206901"))
        self.assertEqual([issued for issued, _ in read_rows(reports, 2)], [date(2026, 11, 16)] * 2)
        with self.assertRaisesRegex(RuntimeError, "City catalog reports 3"):
            read_rows(reports, 3)
        with self.assertRaisesRegex(RuntimeError, "unique permit and folder IDs"):
            read_rows(export(sample(), sample()), 2)

    def test_city_detail_confirms_issue_date_and_excludes_the_official_additional_address(self):
        issue_date = date(2026, 11, 16)
        request = Mock(side_effect=[permit_detail(), permit_detail(property_code="40"), permit_detail("11/15/2026")])
        permit, link = read_verified_detail(sample(), issue_date, request)
        self.assertEqual(permit["Verified status"], "Under Inspection")
        self.assertTrue(link.endswith("?folderRSN=2206900"))
        self.assertIsNone(read_verified_detail(sample(), issue_date, request))
        with self.assertRaisesRegex(RuntimeError, "disagreed with the issue export"):
            read_verified_detail(sample(), issue_date, request)
