"""Read the City of Garden Grove's published annual issued-building CSVs."""

import csv
from datetime import date
from http.client import IncompleteRead
import io
import re


HEADERS = (
    "PROJECT", "PERMIT", "ADDRESS", "APN", "WORK TYPE", "STATUS", "APPLICANT",
    "CONTRACTOR", "DESCRIPTION", "CREATED", "ISSUED", "FINALED", "VALUATION",
    "BILLED", "PAID",
)
PERMIT_NUMBER = re.compile(r"20\d{2}-\d{5}")
ISSUED_STATUSES = {"Issued", "Inspections", "Finaled"}
NEW_DWELLING = {
    "New Single Family Residence": r"SFR|single[- ]family (?:home|residence|dwelling)",
    "New Duplex": r"duplex",
    "New Multi-Family": r"townhome|townhouse",
}
PRIMARY_WORK = {
    kind: re.compile(
        rf"\b(?:construct|build)\s+(?:\(N\)|new)\s+(?:\d+[- ]story\s+)?(?:{dwelling})\b",
        re.I,
    )
    for kind, dwelling in NEW_DWELLING.items()
}
EXCLUDED_WORK = re.compile(
    r"\b(?:after[- ]the[- ]fact|as[- ]built|foundation[- ]only|phase[- ]only)\b",
    re.I,
)


def parse_report(payload, year):
    reader = csv.DictReader(io.StringIO(payload.decode("utf-8-sig"), newline=""), strict=True)
    if tuple(reader.fieldnames or ()) != HEADERS:
        raise RuntimeError("Garden Grove official annual issue report changed its columns")
    seen = set()
    for row in reader:
        if None in row or any(value is None for value in row.values()):
            raise RuntimeError("Garden Grove annual issue report has an incomplete row")
        number = row["PERMIT"].strip()
        issued = date.fromisoformat(row["ISSUED"])
        if not PERMIT_NUMBER.fullmatch(number) or issued.year != year or number in seen:
            raise RuntimeError("Garden Grove annual issue report did not reconcile IDs and dates")
        seen.add(number)
        yield issued, row


def read_garden_grove(config, start, end, request):
    for year in range(start.year, end.year + 1):
        url = config["source_url"].format(year=year)
        try:
            with request(url) as response:
                payload = response.read()
        except IncompleteRead as error:
            raise RuntimeError(f"Garden Grove annual issue report for {year} was incomplete") from error
        for issued, row in parse_report(payload, year):
            if not start <= issued <= end or row["STATUS"] not in ISSUED_STATUSES:
                continue
            scope = PRIMARY_WORK.get(row["WORK TYPE"])
            work = " ".join(row["DESCRIPTION"].split())
            if (scope and scope.search(work) and not EXCLUDED_WORK.search(work)
                    and ", Garden Grove CA " in row["ADDRESS"]):
                yield row, url
