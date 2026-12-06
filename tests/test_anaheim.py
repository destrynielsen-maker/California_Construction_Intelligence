from datetime import date, timezone
import json
from pathlib import Path
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import collect


class AnaheimTests(unittest.TestCase):
    def test_exact_date_work_scope_explicit_units_and_evidence(self):
        sources = json.loads((Path(__file__).parents[1] / "source.json").read_text(encoding="utf-8"))["additional_sources"]
        config = next(source for source in sources if source["issuer"] == "Anaheim")
        source_url = config["source_url"]
        townhomes = {
            "CASENUMBER": "BLD2026-01671", "PERMITISSUED": "2026-11-12",
            "TYPEOFWORK": "New Residential Construction", "CENSUSCODE": "105 Five or More Family Buildings",
            "ADDRESS": "123 Example Rd", "CASESTATUS": "Issued", "JOBVALUATION": "2,328,572",
            "CONTRACTORSNAME": "Example &amp; Co.",
            "DESCRIPTION": "New Residential Construction: 12,203 Sq. Ft. To Construct (8) 3-story Attached Townhomes.",
        }
        restaurant = {
            **townhomes, "CASENUMBER": "BLD2025-04193", "PERMITISSUED": "2026-12-02",
            "TYPEOFWORK": "New Commercial Construction", "CENSUSCODE": "328 Other Nonresidential Buildings",
            "DESCRIPTION": "DTD - Building K - New Commercial Construction: 19,180 Sq Ft Two-story Bakery/Restaurant.",
        }
        accessory = {**townhomes, "CASENUMBER": "BLD2026-02714",
                     "DESCRIPTION": "New Residential Construction: detached accessory dwelling unit."}
        bridge = {**restaurant, "CASENUMBER": "BLD2025-06222",
                  "DESCRIPTION": "New Commercial Construction: covered pedestrian bridge."}
        window = (date(2026, 10, 23), date(2026, 12, 6))
        with patch("collect.read_arcgis", return_value=[
            (row, source_url) for row in (townhomes, restaurant, accessory, bridge)
        ]):
            rows = collect.pull(config, *window, timezone.utc)
        self.assertEqual(set(rows), {"CA:ANAHEIM:BLD2026-01671", "CA:ANAHEIM:BLD2025-04193"})
        housing = rows["CA:ANAHEIM:BLD2026-01671"]
        self.assertEqual((housing["issue_date"], housing["classification"], housing["units"]),
                         ("2026-11-12", "MULTIFAMILY", 8))
        self.assertEqual(housing["contractor"], "Example & Co.")
        where = parse_qs(urlsplit(housing["source_url"]).query)["where"]
        self.assertEqual(where, ["CASENUMBER = 'BLD2026-01671'"])
        commerce = rows["CA:ANAHEIM:BLD2025-04193"]
        self.assertEqual((commerce["issue_date"], commerce["classification"], commerce["units"]),
                         ("2026-12-02", "COMMERCIAL", None))
