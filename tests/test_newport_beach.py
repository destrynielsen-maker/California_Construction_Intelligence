from datetime import date, datetime, timezone
import unittest
from unittest.mock import patch

from collect import check_controls, read_newport_beach


def row(number="XR2026-1429", description="NEW DUPLEX WITH ATTACHED GARAGE"):
    return {
        "NUMBER_KEY": number.ljust(18),
        "ADDS": "711 GOLDENROD AVE",
        "SUB_TYPE_TEXT": "NEW",
        "DESCRIP": description,
        "DATE_B": int(datetime(2026, 12, 7, tzinfo=timezone.utc).timestamp() * 1000),
        "ENERGOV_LINK": "https://css.newportbeachca.gov/EnerGov_Prod/SelfService#/permit/7f21d97c-75ca-449a-8142-971deb4f34dc",
    }


class NewportBeachTests(unittest.TestCase):
    def test_only_primary_homes_and_duplexes_receive_an_individual_case_link(self):
        valid = row()
        home = row("XR2026-1526", "NEW SFR & GARAGE")
        accessory = row("XR2026-1850", "SFR - ADDITIONAL SCOPE FOR ATTACHED ADU")
        config = {"fields": {"address": "ADDS", "permit_type": "Building category"},
                  "classification_field": "Building category"}
        with patch("collect.read_arcgis", return_value=[(item, "") for item in (valid, home, accessory)]) as source:
            accepted = list(read_newport_beach(config, date(2026, 11, 1), date(2026, 12, 7)))

        self.assertEqual([r["Building category"] for r, _ in accepted], ["Duplex", "Detached single-family home"])
        self.assertTrue(all(link == valid["ENERGOV_LINK"] for _, link in accepted))
        self.assertNotIn("Building category", source.call_args.kwargs["out_fields"])

    def test_unverified_detail_or_date_fails_the_collection(self):
        config = {"fields": {"permit_type": "Building category"}, "classification_field": "Building category"}
        for issue in (
            {**row(), "ENERGOV_LINK": "https://www.example.com/#/permit/123"},
            {**row(), "DATE_B": row()["DATE_B"] + 3600000},
        ):
            with self.subTest(issue=issue), patch("collect.read_arcgis", return_value=[(issue, "")]):
                with self.assertRaisesRegex(RuntimeError, "did not reconcile"):
                    list(read_newport_beach(config, date(2026, 12, 1), date(2026, 12, 7)))

    def test_active_controls_can_disappear_only_during_routine_refresh(self):
        config = {
            "state": "CA", "issuer": "Newport Beach", "controls_may_leave_source": True,
            "controls": [{"id": "XR2026-1429", "date": "2026-12-07", "classification": "MULTIFAMILY"}],
        }
        start, end = date(2026, 11, 1), date(2026, 12, 7)
        check_controls(config, {}, start, end, acceptance=False)
        with self.assertRaisesRegex(RuntimeError, "did not match its issue date"):
            check_controls(config, {}, start, end)
        seen = {"CA:NEWPORT BEACH:XR2026-1429": {"issue_date": "2026-12-06", "classification": "MULTIFAMILY"}}
        with self.assertRaisesRegex(RuntimeError, "did not match its issue date"):
            check_controls(config, seen, start, end, acceptance=False)
