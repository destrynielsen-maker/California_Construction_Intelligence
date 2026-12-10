import csv
from datetime import date, datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

import collect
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
    def test_access_hold_skips_publisher_and_retains_verified_history(self):
        root = Path(__file__).resolve().parents[1]
        settings = collect.load_json(root / "source.json", {})
        held_sources = [source for source in collect.configured_sources(settings) if source.get("collection_hold")]
        self.assertEqual([source["issuer"] for source in held_sources], ["Newport Beach"])
        held_source = held_sources[0]
        prior_records = [
            permit for permit in collect.load_json(root / "data" / "permits.json", {})["permits"]
            if permit["issuer"] == "Newport Beach"
        ]
        self.assertTrue(prior_records)
        prior_health = collect.previous_sources(
            collect.load_json(root / "data" / "source-health.json", {})
        )["Newport Beach"]
        active_source = {
            "state": "CA", "issuer": "San Diego", "adapter": "csv", "id_field": "ID",
            "source_url": "https://example.test/issued", "attribution": "Active test source",
            "scope": "Verified fixture permits", "control": {"id": "P-1", "date": "2026-12-10"},
        }
        config = {**active_source, "additional_sources": [held_source]}
        control = collect.normalize(active_source, active_source["source_url"], {"ID": "P-1"}, date(2026, 12, 10))
        prior_by_key = {permit["key"]: permit for permit in prior_records}

        def held_feed_items(folder, name):
            feed = ElementTree.parse(folder / f"{name}.xml")
            return {
                item.findtext("guid"): (item.findtext("pubDate"), item.findtext("link"))
                for item in feed.findall("./channel/item") if item.findtext("guid") in prior_by_key
            }

        with TemporaryDirectory() as temp:
            data, public, baseline = (Path(temp) / part for part in ("data", "public", "baseline"))
            collect.dump_json(data / "permits.json", {"permits": prior_records})
            collect.dump_json(data / "source-health.json", {"sources": [prior_health]})
            collect.write_feeds(baseline, config, prior_records, active_source["source_url"])
            with patch("collect.pull", return_value={control["key"]: control}) as pull:
                for day, acceptance in ((10, False), (11, True)):
                    timestamp = datetime(2026, 12, day, 23, tzinfo=timezone.utc)
                    result = collect.run(config, data, public, timestamp.date(),
                                         acceptance=acceptance, timestamp=timestamp)
                    active, held = result["sources"]
                    self.assertEqual(active["status"], "successful")
                    self.assertEqual(held["status"], "held")
                    self.assertEqual(held["retained_count"], len(prior_records))
                    self.assertIsNone(held["collected_count"])
                    self.assertIn("HTTP 403", held["limitation"])
                    for field in ("last_attempt_at", "last_successful_refresh", "latest_official_record_date",
                                  "latest_collected_record_date", "coverage_start", "coverage_end"):
                        self.assertEqual(held[field], prior_health[field])
                    self.assertEqual(collect.load_json(public / "data" / "sources.json", {})["generated_at"],
                                     timestamp.isoformat())
                self.assertEqual([attempt.args[0]["issuer"] for attempt in pull.call_args_list],
                                 ["San Diego", "San Diego"])

            published = collect.load_json(public / "data" / "permits.json", {})["permits"]
            self.assertEqual({permit["key"]: permit for permit in published if permit["key"] in prior_by_key},
                             prior_by_key)
            with (public / "data" / "permits.csv").open(encoding="utf-8", newline="") as stream:
                csv_dates = {record["key"]: record["issue_date"] for record in csv.DictReader(stream)}
            self.assertEqual(csv_dates, {record["key"]: record["issue_date"] for record in published})
            for feed in collect.FEEDS:
                self.assertEqual(held_feed_items(baseline, feed), held_feed_items(public / "feeds", feed))
            self.assertIn("Collection is on access hold",
                          (public / "data" / "source-health.csv.html").read_text(encoding="utf-8"))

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
