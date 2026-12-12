"""Collect and publish the verified issued-building scope in source.json."""

import argparse
import csv
from datetime import date, datetime, time, timedelta, timezone
from email.utils import format_datetime
from html import escape, unescape
import io
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET
from zoneinfo import ZoneInfo

from garden_grove_annual import read_garden_grove
from irvine_public import read_irvine
from san_jose_public import read_san_jose


USER_AGENT = "Construction Intelligence public building permit collector"
FORMULA_PREFIXES = ("=", "+", "-", "@", "＝", "＋", "－", "＠")
FEEDS = {
    "new-construction": None,
    "single-family": "SINGLE_FAMILY",
    "multifamily": "MULTIFAMILY",
    "commercial": "COMMERCIAL",
    "top-opportunities": None,
}
ANAHEIM_ATTACHED_UNITS = re.compile(
    r"\bto\s+construct\s+\(([5-9]|[1-9]\d{1,2})\)\s+"
    r"(?:\d+[- ]story\s+)?attached\s+(?:townhomes|condos)\b",
    re.IGNORECASE,
)
ANAHEIM_BAKERY_RESTAURANT = re.compile(
    r"\bnew commercial construction:\s*[\d,]+\s+sq\.?\s*ft\.?\s+"
    r"(?:[\w-]+\s+){0,3}bakery\s*/\s*restaurant\b",
    re.IGNORECASE,
)
OPTIONAL_FIELDS = (
    "address", "project_name", "description", "permit_type", "source_status",
    "contractor", "valuation", "units", "city", "county",
)
PERMIT_FIELDS = (
    "key", "state", "jurisdiction", "issuer", "permit_number", "permit_id",
    "record_kind", "stage", "issue_date", "issued_date", "issued_flag",
    "classification", *OPTIONAL_FIELDS, "source_name", "source_url",
    "first_observed_at", "last_observed_at", "revisions",
)
HEALTH_FIELDS = (
    "state", "issuer", "record_kind", "source_name", "source_url", "status",
    "freshness", "last_attempt_at", "last_successful_refresh",
    "latest_official_record_date", "latest_collected_record_date",
    "coverage_start", "coverage_end", "collected_count", "retained_count",
    "limitation",
)


def request(url):
    return urlopen(Request(url, headers={"User-Agent": USER_AGENT}), timeout=45)


def write_text(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(
        mode="w", encoding="utf-8", newline="", dir=path.parent, delete=False
    ) as target:
        target.write(value)
        temp = Path(target.name)
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def load_json(path, default):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8-sig"))
    return default


def dump_json(path, value):
    write_text(path, json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n")


def csv_cell(value):
    if isinstance(value, (bool, list, dict)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if isinstance(value, str) and (
        value.startswith(("\t", "\r", "\n")) or value.lstrip().startswith(FORMULA_PREFIXES)
    ):
        return "'" + value
    return value


def write_csv(path, fields, rows):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({field: csv_cell(row.get(field)) for field in fields})
    write_text(path, stream.getvalue())


def write_csv_reader(path, title):
    content = path.read_text(encoding="utf-8")
    write_text(path.with_suffix(".csv.html"), (
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        f'<title>{escape(title)}</title><h1>{escape(title)}</h1>'
        f'<p><a href="{escape(path.name)}">Download the original CSV</a></p>'
        f'<pre>{escape(content, quote=False)}</pre></html>\n'
    ))


def source_timezone(config):
    if "date_utc_offset_minutes" in config:
        return timezone(timedelta(minutes=config["date_utc_offset_minutes"]))
    return ZoneInfo(config["date_timezone"]) if config.get("date_timezone") else timezone.utc


def official_date(value, config, civil_timezone):
    if value in ("", None):
        return None
    date_format = config.get("date_format", "iso")
    if date_format == "epoch_ms":
        return datetime.fromtimestamp(int(value) / 1000, civil_timezone).date()
    if date_format == "floating_iso":
        parsed = datetime.fromisoformat(value)
        if "T" not in value or parsed.tzinfo is not None:
            raise ValueError("The official issue date must be an unzoned civil timestamp")
        return parsed.date()
    if date_format == "iso":
        return date.fromisoformat(str(value).strip()[:10])
    return datetime.strptime(str(value).strip(), date_format).date()


def configured_fields(config):
    return sorted(set(filter(None, [
        config["id_field"],
        config["date_field"],
        config.get("oid_field"),
        config.get("classification_field"),
        *config.get("fields", {}).values(),
        *config.get("filter_values", {}),
        *config.get("include_patterns", {}),
        *config.get("exclude_patterns", {}),
        *config.get("address_parts", []),
    ])))


def arcgis(source, **params):
    url = f"{source.rstrip('/')}/query?{urlencode({'f': 'json', **params})}"
    with request(url) as response:
        result = json.load(response)
    if "error" in result:
        message = result["error"].get("message", "unknown error")
        raise RuntimeError(f"ArcGIS returned an error: {message}")
    return result


def read_arcgis(config, start, end, *, out_fields=None):
    date_field, id_field = config["date_field"], config["id_field"]
    stop = end + timedelta(days=1)
    scope = config.get("where", "1=1")
    where = (
        f"({scope}) AND {id_field} IS NOT NULL"
        f" AND {date_field} >= TIMESTAMP '{start} 00:00:00'"
        f" AND {date_field} < TIMESTAMP '{stop} 00:00:00'"
    )
    return read_arcgis_rows(config, where, out_fields=out_fields)


def read_arcgis_rows(config, where, *, out_fields=None):
    source = config["source_url"]
    oid_field = config["oid_field"]
    limit = config.get("page_size", 500)
    count = arcgis(source, where=where, returnCountOnly="true")["count"]
    records = []
    for offset in range(0, count, limit):
        result = arcgis(
            source, where=where, returnGeometry="false",
            outFields=",".join(out_fields or configured_fields(config)),
            orderByFields=f"{oid_field} ASC", resultOffset=offset, resultRecordCount=limit,
        )
        page = [feature["attributes"] for feature in result["features"]]
        if len(page) != min(limit, count - offset):
            raise RuntimeError(f"ArcGIS page at offset {offset} has unexpected length")
        records.extend(page)
    oids = [row[oid_field] for row in records]
    if len(set(oids)) != count or any(oid is None for oid in oids):
        raise RuntimeError("ArcGIS object identifiers did not reconcile to the count")
    if arcgis(source, where=where, returnCountOnly="true")["count"] != count:
        raise RuntimeError("ArcGIS count changed during pagination")
    return [(record, source) for record in records]


def read_sacramento_issued(config, start, end):
    # The City stores its report event date as text, separate from the current status.
    month = start.replace(day=1)
    month_filters = set()
    while month <= end:
        for prefix in {str(month.month), f"{month.month:02}"}:
            month_filters.add(f"Status_Date LIKE '{prefix}/%/{month.year}'")
        month = (month.replace(day=28) + timedelta(days=4)).replace(day=1)
    where = f"({config['where']}) AND ({' OR '.join(sorted(month_filters))})"
    required = {"Type", "Category", "Sub_Type", "Rpt_Status"}
    fields = sorted(set(configured_fields(config)) | required)
    records = []
    for row, source in read_arcgis_rows(config, where, out_fields=fields):
        if (row["Type"], row["Category"], row["Sub_Type"], row["Rpt_Status"], row["House_Count"]) != (
            "Residential", "Single Family", "Production Permit", "Issued", 1
        ):
            raise RuntimeError("Sacramento returned a row outside the issued production-home scope")
        work = " ".join((row["Work_Desc"] or "").split())
        if (re.fullmatch(r"RES-\d{7}", row["Application"] or "")
                and usable(row["Address"])
                and re.match(r"new,\s*plan number\b", work, re.I)
                and re.search(r"\bsingle family\b", work, re.I)
                and not re.search(
                    r"\b(?:townhomes?|duplex|accessory dwelling|foundation[- ]only|ADU|model homes?)\b",
                    work, re.I,
                )):
            records.append((row, source))
    return records


def read_anaheim(config, start, end):
    for row, source in read_arcgis(config, start, end):
        description = row["DESCRIPTION"] or ""
        work_type = row["TYPEOFWORK"]
        if work_type == "New Residential Construction":
            if ANAHEIM_ATTACHED_UNITS.search(description):
                yield row, source
        elif ANAHEIM_BAKERY_RESTAURANT.search(description):
            yield row, source


def read_newport_beach(config, start, end):
    fields = ("OBJECTID", "NUMBER_KEY", "ADDS", "DESCRIP", "DATE_B", "VAL_TOTAL", "ENERGOV_LINK", "SUB_TYPE_TEXT")
    for row, _ in read_arcgis(config, start, end, out_fields=fields):
        description = " ".join((row["DESCRIP"] or "").split())
        family = re.match(r"^NEW (?:SFR\b|SINGLE[- ]FAMILY\b)", description, re.I)
        duplex = re.match(r"^(?:NEW )?DUPLEX\b", description, re.I)
        if not (family or duplex) or re.search(r"\b(?:as[- ]built|foundation[- ]only)\b", description, re.I):
            continue

        number = (row["NUMBER_KEY"] or "").strip()
        address = (row["ADDS"] or "").strip()
        stamp = row["DATE_B"]
        issued = datetime.fromtimestamp(stamp / 1000, timezone.utc) if type(stamp) is int else None
        evidence = (row["ENERGOV_LINK"] or "").strip()
        link = urlsplit(evidence)
        if (
            not re.fullmatch(r"XR20\d{2}-\d{4}", number)
            or (row["SUB_TYPE_TEXT"] or "").strip() != "NEW"
            or not address
            or issued is None
            or issued.time() != time()
            or link.scheme != "https"
            or link.netloc != "css.newportbeachca.gov"
            or link.path != "/EnerGov_Prod/SelfService"
            or not re.fullmatch(r"/permit/[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", link.fragment)
        ):
            raise RuntimeError(f"Newport Beach official identity, issue date or case link did not reconcile for {number}")

        yield {
            **row, "ADDS": f"{address}, Newport Beach, CA", "DESCRIP": description,
            "DATE_B": issued.date().isoformat(),
            "Building category": "Duplex" if duplex else "Detached single-family home",
        }, evidence



def read_csv(config, start, end):
    template = config["source_url"]
    urls = (
        [template.format(year=year) for year in range(start.year, end.year + 1)]
        if "{year}" in template else [template]
    )
    expected = set(configured_fields(config))
    filters = config.get("filter_values", {})
    include = {field: re.compile(pattern) for field, pattern in config.get("include_patterns", {}).items()}
    exclude = {field: re.compile(pattern) for field, pattern in config.get("exclude_patterns", {}).items()}
    records = []
    for url in urls:
        with request(url) as response, io.TextIOWrapper(
            response, encoding="utf-8-sig", newline=""
        ) as stream:
            reader = csv.DictReader(stream, strict=True)
            missing = expected - set(reader.fieldnames or [])
            if missing:
                raise RuntimeError(f"Official CSV is missing fields: {', '.join(sorted(missing))}")
            records.extend(
                (row, url) for row in reader
                if all((row[field] or "").strip() in values for field, values in filters.items())
                and all(regex.search(row[field] or "") for field, regex in include.items())
                and not any(regex.search(row[field] or "") for field, regex in exclude.items())
            )
    return records


# LADBS classifies accessory structures as Bldg-New too. Require a principal
# use and work text that explicitly describes a new or replacement building.
LA_SCOPE = {
    "Dwelling - Single Family": re.compile(
        r"(?:\bnew\b|\(n\)|\bwildfire rebuild\b)[^.;]{0,120}"
        r"\b(?:sfd|sfr|single[ -]+family|single[ -]+dwelling)\b", re.I,
    ),
    "Duplex": re.compile(
        r"(?:\bnew\b|\(n\))[^.;]{0,100}\b(?:duplex|two[ -]+family dwelling)\b", re.I,
    ),
    "Apartment": re.compile(
        r"(?:\bnew\b|\(n\))[^.;]{0,125}\b(?:apartment|affordable housing)\b", re.I,
    ),
    "Office": re.compile(
        r"(?:\bnew\b|\(n\))[^.;]{0,100}\b(?:office|commercial) building\b", re.I,
    ),
    "Catering Establishment": re.compile(
        r"(?:\bnew\b|\(n\)|\bbuild\b)[^.;]{0,90}\b(?:central|commercial) kitchen\b", re.I,
    ),
}
LA_NON_PRIMARY = re.compile(
    r"\b(?:foundation(?: and podium)?[ -]+only|shell[ -]+only|"
    r"supplemental(?: permit)? to|as[ -]+built|final[ -]+only)\b", re.I,
)


def socrata(source, **params):
    with request(f"{source}?{urlencode(params)}") as response:
        rows = json.load(response)
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise RuntimeError("Socrata did not return its normal list of rows")
    return rows


def read_los_angeles(config, start, end):
    source = config["source_url"]
    stop = end + timedelta(days=1)
    where = (
        "permit_group = 'Building' AND permit_type = 'Bldg-New'"
        " AND permit_nbr IS NOT NULL"
        " AND ((permit_sub_type = '1 or 2 Family Dwelling'"
        " AND use_desc IN ('Dwelling - Single Family', 'Duplex'))"
        " OR (permit_sub_type = 'Apartment' AND use_desc = 'Apartment')"
        " OR (permit_sub_type = 'Commercial' AND use_desc IN ('Office', 'Catering Establishment')))"
        f" AND issue_date >= '{start}T00:00:00' AND issue_date < '{stop}T00:00:00'"
    )
    fields = configured_fields(config)
    records = []
    for row in counted_socrata_rows(config, where, fields):
        work = " ".join((row.get("work_desc") or "").split())
        work = re.sub(r"^\W*e\s*[- ]?plan[\s:*–-]*", "", work, flags=re.I)
        scope = LA_SCOPE[row["use_desc"]]
        if scope.search(work[:180]) and not LA_NON_PRIMARY.search(work):
            records.append(({field: row.get(field) for field in fields}, source))
    return records


def counted_socrata_rows(config, where, fields):
    source, issuer = config["source_url"], config["issuer"]
    id_field, date_field = config["id_field"], config["date_field"]

    def row_count():
        counts = socrata(source, **{"$select": "count(*) as n", "$where": where})
        if len(counts) != 1 or "n" not in counts[0]:
            raise RuntimeError(f"{issuer} did not return a collection count")
        count = int(counts[0]["n"])
        if count < 0:
            raise RuntimeError(f"{issuer} returned an invalid collection count")
        return count

    count = row_count()
    select = ", ".join([":id AS source_row_id", *fields])
    limit = config["page_size"]
    seen = set()
    for offset in range(0, count, limit):
        page = socrata(source, **{
            "$select": select, "$where": where,
            "$order": f"{id_field} ASC, :id ASC", "$offset": offset, "$limit": limit,
        })
        if len(page) != min(limit, count - offset):
            raise RuntimeError(f"{issuer} page at offset {offset} has unexpected length")
        for row in page:
            row_id = row["source_row_id"]
            if not row_id or row_id in seen or not row[date_field] or not row[id_field].strip():
                raise RuntimeError(f"{issuer} page has a missing date or identifier or a repeated row")
            seen.add(row_id)
            yield row
    if row_count() != count:
        raise RuntimeError(f"{issuer} count changed during pagination")


SF_SCOPE = {
    "apartments": re.compile(r"\b(?:apartments?|residential units)\b", re.I),
    "office": re.compile(r"\b(?:building|facility|offices?|stor(?:y|ies))\b", re.I),
}
SF_NEW_PRIMARY = re.compile(r"^(?:to\s+)?(?:erect|construct(?:ion of)?|build)\b", re.I)
SF_NON_PRIMARY = re.compile(
    r"\b(?:adu|accessory dwelling|foundation[ -]+only|shell[ -]+only|"
    r"retaining wall|supplemental|alteration|addition to)\b", re.I,
)


def read_san_francisco(config, start, end):
    stop = end + timedelta(days=1)
    where = (
        "permit_type IN ('1','2') AND primary_address_flag = 'Y' AND status = 'issued'"
        " AND permit_number IS NOT NULL"
        f" AND issued_date >= '{start}T00:00:00' AND issued_date < '{stop}T00:00:00'"
    )
    fields = configured_fields(config)
    evidence_fields = sorted(set(fields) | {"permit_type", "primary_address_flag"})
    seen = set()
    records = []
    for row in counted_socrata_rows(config, where, evidence_fields):
        number = row["permit_number"]
        if (not re.fullmatch(r"[0-9]{12}", number) or number in seen
                or row.get("primary_address_flag") != "Y" or row.get("permit_type") not in {"1", "2"}
                or row.get("status") != "issued"):
            raise RuntimeError("San Francisco primary address, permit ID or issued scope did not reconcile")
        issued = official_date(row["issued_date"], config, source_timezone(config))
        if not start <= issued <= end:
            raise RuntimeError("San Francisco issue falls outside the requested civil date window")
        seen.add(number)
        scope = SF_SCOPE.get(row.get("proposed_use"))
        work = " ".join((row.get("description") or "").split())
        if (scope and SF_NEW_PRIMARY.search(work) and scope.search(work)
                and not SF_NON_PRIMARY.search(work)):
            records.append(({field: row.get(field) for field in fields}, config["source_url"]))
    return records


SAN_DIEGO_COUNTY_SCOPE = {
    "record_group": "LUEG-PDS",
    "record_type": "Building",
    "record_subtype": "PC-Permit",
    "record_category": "New Primary Residential SFD-MH",
    "primary_scope_code": "1010 - RES - New Primary Residential Structure",
}
SAN_DIEGO_COUNTY_WORK = re.compile(r"^[ \t]*Description of Work\s*:\s*([^\r\n]+)", re.I | re.M)
SAN_DIEGO_COUNTY_DWELLING = re.compile(
    r"\b(?:SFD|SFR|single[ -]family (?:home|dwelling|residence))\b", re.I,
)
SAN_DIEGO_COUNTY_ACCESSORY = re.compile(
    r"\b(?:J?ADU|accessory dwelling|existing|tiny home|garage|grading|retaining wall)\b", re.I,
)
SAN_DIEGO_COUNTY_NON_PRIMARY = re.compile(
    r"\b(?:as[ -]built|FICO|tiny home on wheels|phase[ -]+only|"
    r"(?:foundation|shell|demolition|framing|repairs?|remodel(?:ing)?)[ -]+only|"
    r"(?:only|limited to)\s+(?:the\s+)?(?:foundation|shell|demolition|framing|repairs?|remodel(?:ing)?))\b",
    re.I,
)


def read_san_diego_county(config, start, end):
    stop = end + timedelta(days=1)
    where = " AND ".join(f"{field} = '{value}'" for field, value in SAN_DIEGO_COUNTY_SCOPE.items())
    where += (
        " AND record_id IS NOT NULL"
        f" AND issued_date >= '{start}T00:00:00' AND issued_date < '{stop}T00:00:00'"
    )
    fields = configured_fields(config)
    evidence_fields = sorted(set(fields) | SAN_DIEGO_COUNTY_SCOPE.keys())
    civil_timezone = source_timezone(config)
    seen = set()
    records = []
    for row in counted_socrata_rows(config, where, evidence_fields):
        number = row["record_id"]
        if (not re.fullmatch(r"PDS[0-9]{4}-RESPRI-[0-9]{6}", number) or number in seen
                or any(row.get(field) != value for field, value in SAN_DIEGO_COUNTY_SCOPE.items())):
            raise RuntimeError("San Diego County permit ID or primary residential scope did not reconcile")
        issued = official_date(row["issued_date"], config, civil_timezone)
        if not start <= issued <= end:
            raise RuntimeError("San Diego County issue date falls outside the requested civil window")
        seen.add(number)
        work = SAN_DIEGO_COUNTY_WORK.search(row.get("use") or "")
        if not work:
            continue
        description = " ".join(work[1].split())
        dwelling = SAN_DIEGO_COUNTY_DWELLING.search(description)
        if (dwelling and not SAN_DIEGO_COUNTY_ACCESSORY.search(description[:dwelling.start()])
                and not SAN_DIEGO_COUNTY_NON_PRIMARY.search(description)):
            row["use"] = description
            records.append(({field: row.get(field) for field in fields}, config["source_url"]))
    return records


CORONA_NEW_DWELLING = re.compile(
    r"\bnew single[- ]family (?:dwelling|residence|home)\b", re.I,
)
CORONA_NON_PRIMARY = re.compile(
    r"\b(?:adu|accessory dwelling|model (?:plan|home)|sales office|"
    r"(?:foundation|grading|shell|framing)[ -]+only|remodel|addition to)\b", re.I,
)


def read_corona(config, start, end):
    stop = end + timedelta(days=1)
    where = (
        "permittype = 'SINGLE FAMILY NEW DETACHED' AND permitsubtype = 'NEW'"
        " AND site_city = 'CORONA' AND status IN ('ISSUED','FINALED')"
        " AND permit_no IS NOT NULL"
        f" AND issued >= '{start}T00:00:00' AND issued < '{stop}T00:00:00'"
    )
    fields = sorted(set(configured_fields(config)) | {"permitsubtype", "site_city"})
    civil_timezone = source_timezone(config)
    records = []
    seen = set()
    for row in counted_socrata_rows(config, where, fields):
        number = row["permit_no"]
        issued = official_date(row["issued"], config, civil_timezone)
        if (not re.fullmatch(r"B[0-9]{2}-[0-9]{5}", number) or number in seen
                or row.get("permittype") != "SINGLE FAMILY NEW DETACHED"
                or row.get("permitsubtype") != "NEW" or row.get("site_city") != "CORONA"
                or row.get("status") not in {"ISSUED", "FINALED"}
                or not start <= issued <= end):
            raise RuntimeError("Corona permit identity or official issue window did not reconcile")
        seen.add(number)
        description = " ".join((row.get("description") or "").split())
        if (CORONA_NEW_DWELLING.search(description)
                and not CORONA_NON_PRIMARY.search(description) and usable(row.get("site_addr"))):
            records.append(({field: row.get(field) for field in fields}, config["source_url"]))
    return records


def detail_url(config, link, number):
    safe_number = number.replace("'", "''")
    if config["adapter"] == "garden_grove":
        params = urlencode({"search": number})
        return f"https://ggcity.org/buildingpermit/permits/search?{params}"
    if config["adapter"] in {"los_angeles", "san_francisco", "san_diego_county", "corona"}:
        params = {"$where": f"{config['id_field']} = '{safe_number}'"}
        return f"{link}?{urlencode(params)}"
    if config["adapter"] not in {"arcgis", "anaheim", "sacramento_issued"}:
        return link
    fields = configured_fields(config)
    if config["adapter"] == "sacramento_issued":
        fields.append("Rpt_Status")
    params = {
        "f": "pjson",
        "where": f"{config['id_field']} = '{safe_number}'",
        "outFields": ",".join(fields),
        "returnGeometry": "false",
    }
    return f"{link.rstrip('/')}/query?{urlencode(params)}"


def usable(value):
    return value.strip() or None if isinstance(value, str) else value


def optional_number(value, kind):
    if value is None:
        return None
    number = float(str(value).replace(",", "").replace("$", "").strip())
    if kind == "valuation":
        return number
    if not number.is_integer():
        raise ValueError("Official dwelling unit count is not an integer")
    return int(number)


def normalize(config, source, row, issued):
    number = usable(row[config["id_field"]])
    if number is None:
        raise RuntimeError("A qualified record has no official permit identifier")
    number = str(number)
    issuer, state = config["issuer"], config["state"]
    date_iso = issued.isoformat()
    mapped = {name: usable(row[column]) for name, column in config.get("fields", {}).items()}
    facts = {field: mapped.get(field) for field in OPTIONAL_FIELDS}
    if not facts["address"] and config.get("address_parts"):
        parts = [usable(row[column]) for column in config["address_parts"]]
        facts["address"] = " ".join(str(part) for part in parts if part) or None
    if config["adapter"] == "anaheim":
        if match := ANAHEIM_ATTACHED_UNITS.search(facts["description"] or ""):
            facts["units"] = match[1]
        if facts["contractor"]:
            facts["contractor"] = unescape(facts["contractor"])
    for field in ("valuation", "units"):
        facts[field] = optional_number(facts[field], field)
    facts["city"] = facts["city"] or config.get("city")
    facts["county"] = facts["county"] or config.get("county")
    cl_field = config.get("classification_field")
    cl_value = usable(row[cl_field]) if cl_field else None
    classification = config.get("classification_by_value", {}).get(
        cl_value, config.get("classification_fallback")
    )
    return {
        "key": f"{state}:{issuer.upper()}:{number.upper()}",
        "state": state,
        "jurisdiction": issuer,
        "issuer": issuer,
        "permit_number": number,
        "permit_id": number,
        "record_kind": "building_permit",
        "stage": "issued",
        "issue_date": date_iso,
        "issued_date": date_iso,
        "issued_flag": True,
        "classification": classification,
        **facts,
        "source_name": config["attribution"],
        "source_url": detail_url(config, source, number),
    }


def pull(config, start, end, civil_timezone):
    readers = {
        "arcgis": read_arcgis, "csv": read_csv, "los_angeles": read_los_angeles,
        "san_francisco": read_san_francisco, "irvine": read_irvine,
        "san_diego_county": read_san_diego_county, "anaheim": read_anaheim,
        "corona": read_corona, "newport_beach": read_newport_beach,
        "sacramento_issued": read_sacramento_issued,
    }
    adapter = config["adapter"]
    if adapter == "garden_grove":
        records = read_garden_grove(config, start, end, request)
    elif adapter == "san_jose":
        records = read_san_jose(config, start, end)
    else:
        records = readers[adapter](config, start, end)
    accepted = {}
    for raw, source in records:
        issued = official_date(raw[config["date_field"]], config, civil_timezone)
        if issued is None or not start <= issued <= end:
            continue
        normalized = normalize(config, source, raw, issued)
        key = normalized["key"]
        if key in accepted and accepted[key] != normalized:
            raise RuntimeError(f"Conflicting official rows for {key}")
        accepted[key] = normalized
    return accepted


def check_controls(config, collected, start, end, *, acceptance=True):
    controls = [*config.get("controls", [])]
    if config.get("control"):
        controls.append(config["control"])
    for control in controls:
        issue = date.fromisoformat(control["date"])
        if start <= issue <= end:
            key = f"{config['state']}:{config['issuer'].upper()}:{control['id'].upper()}"
            if not acceptance and config.get("controls_may_leave_source") and key not in collected:
                continue
            if collected.get(key, {}).get("issue_date") != control["date"]:
                raise RuntimeError(f"Official source control {key} did not match its issue date")
            if control.get("classification") and collected[key]["classification"] != control["classification"]:
                raise RuntimeError(f"Official source control {key} did not match its work classification")
    excluded = set(config.get("excluded_ids", []))
    if excluded.intersection(permit["permit_id"] for permit in collected.values()):
        raise RuntimeError("A source control that should be excluded passed the filter")


def merge_history(retained, collected, observed_at):
    history = dict(retained)
    for key, row in collected.items():
        old = history.get(key, {})
        revisions = list(old.get("revisions", []))
        changes = {
            field: {"previous_value": old.get(field), "new_value": value}
            for field, value in row.items()
            if old and old.get(field) != value
        }
        if changes:
            revisions.append({"observed_at": observed_at, "fields": changes})
        history[key] = {
            **row,
            "first_observed_at": old.get("first_observed_at") or observed_at,
            "last_observed_at": observed_at,
            "revisions": revisions,
        }
    return history


def latest(rows):
    return max((row["issue_date"] for row in rows.values()), default=None)


def make_health(config, previous, retained, collected, start, end, now, error):
    hold = config.get("collection_hold")
    unavailable = bool(hold or error)
    latest_date = latest(retained)
    days_old = (end - date.fromisoformat(latest_date)).days if latest_date else None
    stale_days = config.get("freshness_days", 45)
    freshness = "unknown" if days_old is None else "stale" if days_old > stale_days else "fresh"
    if unavailable:
        freshness = "unknown" if freshness == "unknown" else "stale"
    status = "successful"
    limitation = config["scope"]
    if hold:
        status = "held"
        limitation += f" Collection is on access hold. {hold}"
    elif error:
        status = "failed"
        limitation += f" Latest collection failed. {error}"
    return {
        "state": config["state"],
        "issuer": config["issuer"],
        "record_kind": "building_permit",
        "source_name": config["attribution"],
        "source_url": config["source_url"].replace("{year}", str(end.year)),
        "status": status,
        "freshness": freshness,
        "last_attempt_at": previous.get("last_attempt_at") if hold else now,
        "last_successful_refresh": previous.get("last_successful_refresh") if unavailable else now,
        "latest_official_record_date": latest_date,
        "latest_collected_record_date": previous.get("latest_collected_record_date") if unavailable else latest(collected),
        "coverage_start": previous.get("coverage_start") if unavailable else start.isoformat(),
        "coverage_end": previous.get("coverage_end") if unavailable else end.isoformat(),
        "collected_count": None if unavailable else len(collected),
        "retained_count": len(retained),
        "limitation": limitation,
    }


def write_feeds(folder, config, rows, source):
    for name, category in FEEDS.items():
        root = ET.Element("rss", version="2.0")
        channel = ET.SubElement(root, "channel")
        ET.SubElement(channel, "title").text = f"{config['state']} issued permits | {name.replace('-', ' ')}"
        ET.SubElement(channel, "description").text = config["scope"]
        ET.SubElement(channel, "link").text = config.get("site_url", source)
        selected = [row for row in rows if category is None or row["classification"] == category]
        for row in selected[:200]:
            item = ET.SubElement(channel, "item")
            title = row["project_name"] or row["address"] or row["permit_type"] or "Building permit"
            ET.SubElement(item, "title").text = f"{title} ({row['permit_number']})"
            ET.SubElement(item, "description").text = f"Issued {row['issue_date']} by {row['issuer']}"
            ET.SubElement(item, "link").text = row["source_url"]
            ET.SubElement(item, "guid", isPermaLink="false").text = row["key"]
            civil_date = date.fromisoformat(row["issue_date"])
            stamp = datetime.combine(civil_date, time(), tzinfo=timezone.utc)
            ET.SubElement(item, "pubDate").text = format_datetime(stamp, usegmt=True)
        body = ET.tostring(root, encoding="unicode")
        write_text(folder / f"{name}.xml", f'<?xml version="1.0" encoding="UTF-8"?>\n{body}\n')


def publish(public, data, config, rows, health, generated_at):
    snapshot = {
        "schema_version": 1,
        "state": config["state"],
        "generated_at": generated_at,
        "permits": rows,
    }
    health_snapshot = {
        "schema_version": 1,
        "generated_at": generated_at,
        "sources": health,
        "source_health": health,
    }
    dump_json(data / "permits.json", snapshot)
    dump_json(data / "source-health.json", health[0] if len(health) == 1 else health_snapshot)
    dump_json(public / "data" / "permits.json", snapshot)
    dump_json(public / "data" / "sources.json", health_snapshot)
    write_csv(public / "data" / "permits.csv", PERMIT_FIELDS, rows)
    write_csv(public / "data" / "source-health.csv", HEALTH_FIELDS, health)
    area = config["issuer"] if len(health) == 1 else config["state"]
    write_csv_reader(public / "data" / "permits.csv", f"{area} issued building permits")
    write_csv_reader(public / "data" / "source-health.csv", f"{area} source health")
    feed_config = {
        **config,
        "scope": " ".join(source["scope"] for source in configured_sources(config)),
    }
    write_feeds(public / "feeds", feed_config, rows, health[0]["source_url"])
    dashboard = Path(__file__).with_name("dashboard.html")
    write_text(public / "index.html", dashboard.read_text(encoding="utf-8"))
    assets = dashboard.with_name("dashboard-assets")
    for name in (
        "permit-appearance-v1.js", "permit-ui-v1.css", "permit-ui-v1.js", "issued-dashboard-v1.js",
        "permit-geography-v1.css", "permit-geography-v1.js", "dashboard-layout-v1.css",
    ):
        write_text(public / "assets" / name, (assets / name).read_text(encoding="utf-8"))


def configured_sources(config):
    sources = [config, *config.get("additional_sources", [])]
    names = set()
    for source in sources:
        issuer = source["issuer"].strip().casefold()
        if not issuer or issuer in names or source["state"] != config["state"]:
            raise ValueError("Source issuers must be unique within the configured state")
        names.add(issuer)
    return sources


def previous_sources(saved):
    rows = saved["sources"] if "sources" in saved else [saved] if saved.get("issuer") else []
    return {row["issuer"]: row for row in rows}


def run(config, data, public, as_of=None, acceptance=False, timestamp=None):
    now = timestamp or datetime.now(timezone.utc)
    attempted = now.isoformat(timespec="seconds")
    history_path = data / "permits.json"
    saved = load_json(history_path, {"permits": []})
    history = {row["key"]: row for row in saved["permits"]}
    previous_health = previous_sources(load_json(data / "source-health.json", {}))
    source_health = []
    for source in configured_sources(config):
        issuer = source["issuer"]
        civil_timezone = source_timezone(source)
        end = as_of or now.astimezone(civil_timezone).date()
        start = end - timedelta(days=source.get("window_days", 90) - 1)
        retained = {key: row for key, row in history.items() if row["issuer"] == issuer}
        collected = {}
        error = None
        if not source.get("collection_hold"):
            try:
                collected = pull(source, start, end, civil_timezone)
                check_controls(source, collected, start, end, acceptance=acceptance)
            except (OSError, KeyError, ValueError, RuntimeError, csv.Error) as failure:
                if acceptance or not history_path.is_file():
                    raise RuntimeError(f"Official collection failed for {issuer}: {failure}") from failure
                collected = {}
                error = str(failure)
        issuer_history = merge_history(retained, collected, attempted)
        history.update(issuer_history)
        source_health.append(make_health(
            source, previous_health.get(issuer, {}), issuer_history, collected,
            start, end, attempted, error,
        ))
    rows = sorted(history.values(), key=lambda item: (item["issue_date"], item["key"]), reverse=True)
    publish(public, data, config, rows, source_health, attempted)
    if len(source_health) == 1:
        return source_health[0]
    return {"state": config["state"], "sources": source_health}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default=Path("source.json"), type=Path)
    parser.add_argument("--data", default=Path("data"), type=Path)
    parser.add_argument("--public", default=Path("public"), type=Path)
    parser.add_argument("--as-of", type=date.fromisoformat)
    parser.add_argument("--acceptance", action="store_true")
    args = parser.parse_args()
    try:
        health = run(
            load_json(args.config, {}), args.data, args.public,
            args.as_of, args.acceptance,
        )
    except (OSError, KeyError, ValueError, RuntimeError) as exc:
        parser.exit(1, f"{exc}\n")
    print(json.dumps(health, ensure_ascii=False))


if __name__ == "__main__":
    main()
