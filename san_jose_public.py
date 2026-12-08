"""Collect primary new buildings from San José's official issue-date export."""

import csv
from datetime import datetime
from http.client import IncompleteRead
import io
import json
import re
from urllib.parse import urlencode


CATALOG = "https://data.sanjoseca.gov/api/3/action/datastore_search"
DETAIL_API = "https://permits.sanjoseca.gov/api/public-portal/permit/folder/"
DETAIL_PAGE = "https://permits.sanjoseca.gov/public-portal/permit"
HEADERS = (
    "Status", "gx_location", "ASSESSORS_PARCEL_NUMBER", "APPLICANT", "OWNERNAME",
    "CONTRACTOR", "FOLDERNUMBER", "FOLDERDESC", "FOLDERNAME", "SUBTYPEDESCRIPTION",
    "WORKDESCRIPTION", "PERMITAPPROVALS", "ISSUEDATE", "FINALDATE",
    "DWELLINGUNITS", "PERMITVALUATION", "SQUAREFOOTAGE", "FOLDERRSN",
)
PERMIT_NUMBER = re.compile(r"20\d{2}-\d{6}-[A-Z]{2}")
FOLDER_ID = re.compile(r"[1-9]\d+")
SITE_ADDRESS = re.compile(r"^(?P<house>[1-9]\d*)\s+.+,\s*SAN JOSE CA [0-9]{5}(?:-[0-9]{4})?$", re.I)
DETACHED = "1 & 2 Family Detached Dwellings"
COMMERCIAL = "Commercial/Industrial"
PRIMARY_BUILD = re.compile(
    r"\b(?:build|construct)\s+(?:a\s+)?(?:new|\(n\))\s+"
    r"(?:[\w,.&/-]+\s+){0,10}(?:commercial building|building|warehouse|center|clinic|"
    r"school|church|chapel|hotel|office|restaurant|plant|facility|shell)\b",
    re.I,
)
EXCLUDED = re.compile(r"\b(?:as[- ]built|after[- ]the[- ]fact|foundation[- ]only)\b", re.I)


def issue_date(value):
    return datetime.strptime(value, "%m/%d/%Y %I:%M:%S %p").date()


def read_rows(payload, total):
    reader = csv.DictReader(io.StringIO(payload.decode("utf-8-sig"), newline=""), strict=True)
    if tuple(reader.fieldnames or ()) != HEADERS:
        raise RuntimeError("San José official issue export changed its fields")
    rows = []
    numbers = set()
    folders = set()
    for row in reader:
        if None in row or any(value is None for value in row.values()):
            raise RuntimeError("San José official issue export has an incomplete row")
        number, folder = row["FOLDERNUMBER"], row["FOLDERRSN"]
        if not PERMIT_NUMBER.fullmatch(number) or not FOLDER_ID.fullmatch(folder) or number in numbers or folder in folders:
            raise RuntimeError("San José official issue export did not provide unique permit and folder IDs")
        numbers.add(number)
        folders.add(folder)
        rows.append((issue_date(row["ISSUEDATE"]), row))
    if not rows or len(rows) != total:
        raise RuntimeError(f"San José CSV has {len(rows)} rows, but the City catalog reports {total}")
    return rows


def read_verified_detail(row, issued, request):
    number, folder_id = row["FOLDERNUMBER"], row["FOLDERRSN"]
    with request(DETAIL_API + folder_id) as response:
        payload = json.load(response)
    data = payload["data"]
    detail = data["records"]
    folder = detail["folder"]
    address = detail["property"]["address"]
    building_family = detail["validFolder"]["description"]
    subtype, work = detail["validSub"]["description"], detail["validWork"]["description"]
    site = SITE_ADDRESS.fullmatch(row["gx_location"].strip())
    if (
        payload["status"] != "success"
        or data["total"] != 1
        or str(folder["rsn"]) != folder_id
        or detail["permitNumber"].replace(" ", "-") != number
        or datetime.strptime(folder["issueDate"], "%m/%d/%Y").date() != issued
        or building_family != row["FOLDERDESC"]
        or detail["validFolder"]["groupDescription"] != "Building"
        or subtype != row["SUBTYPEDESCRIPTION"]
        or work != row["WORKDESCRIPTION"]
        or not site
        or address["city"].casefold() != "san jose"
        or address["state"] != "CA"
        or str(address["houseNumber"]) != site["house"]
    ):
        raise RuntimeError(f"San José official detail disagreed with the issue export for {number}")

    description = " ".join((folder["description"] or "").split())
    status = detail["validStatus"]["description"]
    if (
        str(detail["property"]["code"]) != "10"
        or not description
        or EXCLUDED.search(description)
        or status.casefold() in {"void", "withdrawn", "cancelled", "canceled", "revoked"}
        or (building_family == COMMERCIAL and not PRIMARY_BUILD.search(description))
    ):
        return None

    evidence_url = DETAIL_PAGE + "?" + urlencode({"folderRSN": folder_id})
    return {**row, "Verified description": description, "Verified status": status}, evidence_url


def read_san_jose(config, start, end, request):
    params = urlencode({"resource_id": config["resource_id"], "limit": 0})
    with request(f"{CATALOG}?{params}") as response:
        catalog = json.load(response)
    count = catalog["result"]
    if not catalog["success"] or type(count["total"]) is not int or count.get("total_was_estimated"):
        raise RuntimeError("San José source catalog did not provide an exact record count")
    try:
        with request(config["source_url"]) as response:
            payload = response.read()
    except IncompleteRead as exc:
        raise RuntimeError("San José official issue export download was incomplete") from exc

    for issued, row in read_rows(payload, count["total"]):
        if not start <= issued <= end or row["WORKDESCRIPTION"] != "New Construction":
            continue
        family, subtype = row["FOLDERDESC"], row["SUBTYPEDESCRIPTION"]
        detached = family == DETACHED and subtype == "Single-Family" and row["DWELLINGUNITS"] == "1"
        if not detached and family != COMMERCIAL:
            continue
        verified = read_verified_detail(row, issued, request)
        if verified:
            yield verified
