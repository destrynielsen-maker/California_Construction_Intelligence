"""Collect issued detached homes and reviewed institutional buildings from San José's public issue-date export."""

import csv
from datetime import datetime
import io
import json
import re
import subprocess
from urllib.parse import urlencode


CATALOG = "https://data.sanjoseca.gov/api/3/action/datastore_search"
DETAIL_PAGE = "https://permits.sanjoseca.gov/public-portal/permit"
HEADERS = (
    "Status", "gx_location", "ASSESSORS_PARCEL_NUMBER", "APPLICANT", "OWNERNAME",
    "CONTRACTOR", "FOLDERNUMBER", "FOLDERDESC", "FOLDERNAME", "SUBTYPEDESCRIPTION",
    "WORKDESCRIPTION", "PERMITAPPROVALS", "ISSUEDATE", "FINALDATE",
    "DWELLINGUNITS", "PERMITVALUATION", "SQUAREFOOTAGE", "FOLDERRSN",
)
PERMIT_NUMBER = re.compile(r"20\d{2}-\d{6}-[A-Z]{2}")
FOLDER_ID = re.compile(r"[1-9]\d+")
SITE_ADDRESS = re.compile(r"^[1-9]\d*\s+.+,\s*SAN JOSE CA [0-9]{5}(?:-[0-9]{4})?$", re.I)
DETACHED = "1 & 2 Family Detached Dwellings"
EXCLUDED = re.compile(
    r"\b(?:as[- ]built|after[- ]the[- ]fact|foundation[- ]only|garage conversion|accessory dwelling|j?adu)\b",
    re.I,
)


def download_public(url):
    # Use the runner's standard HTTP client for the City open-data API and CSV redirect.
    try:
        response = subprocess.run([
            "curl", "--fail", "--silent", "--show-error", "--location",
            "--proto", "=https", "--proto-redir", "=https", "--max-time", "25",
            "--max-filesize", "8000000", url,
        ], check=True, capture_output=True, timeout=30)
    except subprocess.CalledProcessError as exc:
        detail = exc.stderr.decode(errors="replace").strip()
        raise RuntimeError(f"San José official open-data download failed: {detail}") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("San José official open-data download timed out") from exc
    return response.stdout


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


def church_building(row):
    # San José groups these nonresidential projects under CI. Require the
    # complete discipline approvals and a primary building, never a trade.
    return (
        row["FOLDERNUMBER"].endswith("-CI")
        and row["FOLDERDESC"] == "Commercial/Industrial"
        and row["SUBTYPEDESCRIPTION"] == "Church"
        and row["DWELLINGUNITS"] == "0"
        and re.fullmatch(r"[1-9]\d*", row["SQUAREFOOTAGE"]) is not None
        and row["PERMITAPPROVALS"] == "B-4. Complete, E-4. Complete, P-4. Complete, M-4. Complete"
        and re.fullmatch(r"\(BEPM 100%\) (?:MEDITATION CENTER|MASTER ZEN HOUSE|NEW CHURCH|NEW SANCTUARY)",
                         " ".join(row["FOLDERNAME"].upper().split())) is not None
    )


def read_san_jose(config, start, end):
    params = urlencode({"resource_id": config["resource_id"], "limit": 0})
    catalog = json.loads(download_public(f"{CATALOG}?{params}"))
    count = catalog["result"]
    if not catalog["success"] or type(count["total"]) is not int or count.get("total_was_estimated"):
        raise RuntimeError("San José source catalog did not provide an exact record count")

    payload = download_public(config["source_url"])
    for issued, row in read_rows(payload, count["total"]):
        if (
            not start <= issued <= end
            or row["WORKDESCRIPTION"] != "New Construction"
            or EXCLUDED.search(row["FOLDERNAME"])
            or not SITE_ADDRESS.fullmatch(row["gx_location"].strip())
        ):
            continue
        detached = (
            row["FOLDERDESC"] == DETACHED and row["SUBTYPEDESCRIPTION"] == "Single-Family"
            and row["DWELLINGUNITS"] == "1" and row["FOLDERNUMBER"].endswith("-RS")
        )
        if not detached and not church_building(row):
            continue
        evidence_url = DETAIL_PAGE + "?" + urlencode({"folderRSN": row["FOLDERRSN"]})
        yield row, evidence_url
