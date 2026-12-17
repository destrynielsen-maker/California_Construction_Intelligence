import csv
from datetime import date
from io import StringIO
import unittest
from unittest.mock import patch

from san_jose_public import HEADERS, read_rows, read_san_jose


def sample(**fields):
    return {
        **{name: "" for name in HEADERS},
        "gx_location": "1074 Petroni Wy, San Jose CA 95120",
        "FOLDERNUMBER": "2026-138379-RS",
        "FOLDERDESC": "1 & 2 Family Detached Dwellings",
        "FOLDERNAME": "Build a new single-family residence",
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


class SanJosePublicTests(unittest.TestCase):
    def test_snapshot_count_and_ids_reconcile_without_silently_using_partial_data(self):
        reports = export(sample(), sample(FOLDERNUMBER="2026-138380-RS", FOLDERRSN="2206901"))
        self.assertEqual([issued for issued, _ in read_rows(reports, 2)], [date(2026, 11, 16)] * 2)
        with self.assertRaisesRegex(RuntimeError, "City catalog reports 3"):
            read_rows(reports, 3)
        with self.assertRaisesRegex(RuntimeError, "unique permit and folder IDs"):
            read_rows(export(sample(), sample()), 2)

    def test_institutional_requires_issued_full_buildings(self):
        def building(index, **kwargs):
            values = dict(
                FOLDERNUMBER=f"2026-{148276 + index:06d}-CI", FOLDERRSN=str(2216797 + index),
                FOLDERDESC="Commercial/Industrial", SUBTYPEDESCRIPTION="Church",
                DWELLINGUNITS="0", SQUAREFOOTAGE="3938", FOLDERNAME="(BEPM 100%) MEDITATION CENTER ",
                PERMITAPPROVALS="B-4. Complete, E-4. Complete, P-4. Complete, M-4. Complete",
                ISSUEDATE="11/19/2026 12:00:00 AM",
            )
            return sample(**{**values, **kwargs})

        records = export(
            building(0), building(1, PERMITAPPROVALS="B-4. Complete"),
            building(2, FOLDERNAME="(BEPM 100%) NEW CHURCH FOUNDATION ONLY"),
            building(3, FOLDERNAME="(BEPM 100%) MASTER ZEN HOUSE", SQUAREFOOTAGE="959"),
            building(4, DWELLINGUNITS="1"), building(5, SUBTYPEDESCRIPTION="Warehouse"),
            building(6, WORKDESCRIPTION="Alteration"), building(7, SQUAREFOOTAGE="0"),
            building(8, ISSUEDATE="10/19/2026 12:00:00 AM"), building(9, gx_location=""),
        )
        responses = [b'{"success":true,"result":{"total":10}}', records]
        with patch("san_jose_public.download_public", side_effect=responses * 2):
            def pull():
                return list(read_san_jose(
                    {"resource_id": "official", "source_url": "https://data.sanjoseca.gov/report.csv"},
                    date(2026, 11, 1), date(2026, 11, 30),
                ))
            first = pull()
            self.assertEqual(first, pull())
            self.assertEqual([(r["FOLDERNUMBER"], url.split("=")[-1]) for r, url in first],
                             [("2026-148276-CI", "2216797"), ("2026-148279-CI", "2216800")])

    def test_only_verified_single_family_category_is_published(self):
        data = export(
            sample(),
            sample(FOLDERNUMBER="2026-148276-CI", FOLDERRSN="2216797", FOLDERDESC="Commercial/Industrial",
                   SUBTYPEDESCRIPTION="Church", DWELLINGUNITS="0"),
            sample(FOLDERNUMBER="2026-138380-RS", FOLDERRSN="2206901",
                   SUBTYPEDESCRIPTION="ADU   Accessory Dwelling Unit"),
            sample(FOLDERNUMBER="2026-138381-RS", FOLDERRSN="2206902", FOLDERNAME="Garage conversion"),
        )
        with patch("san_jose_public.download_public", side_effect=[
            b'{"success":true,"result":{"total":4,"total_was_estimated":false}}', data,
        ]):
            result = list(read_san_jose(
                {"resource_id": "official", "source_url": "https://data.sanjoseca.gov/report.csv"},
                date(2026, 11, 1), date(2026, 11, 30),
            ))
        self.assertEqual(len(result), 1)
        permit, link = result[0]
        self.assertEqual(permit["FOLDERNUMBER"], "2026-138379-RS")
        self.assertTrue(link.endswith("?folderRSN=2206900"))
