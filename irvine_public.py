"""Read Irvine's signed-out building permit form and explicit issued dates."""
from datetime import datetime, timedelta
from html.parser import HTMLParser
from http.cookiejar import CookieJar
import re
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit
from urllib.request import HTTPCookieProcessor, Request, build_opener


BASE = "https://permits.cityofirvine.org/irvinepermits/Default.asp"
SEARCH = BASE + "?Build=PM.pmPermit.SearchForm&utask=normalview"
RESULTS = BASE + "?Build=PM.pmPermit.ResultsList"
DETAIL_QUERY = re.compile(r"Build=PM\.pmPermit\.MainTab&SetKey=ESMPRMTR\.PERMIT_ID=\d+")
PERMIT_NUMBER = re.compile(r"\d{8}-RBP")
DATE_FORMAT = "%m/%d/%Y"
HEADERS = ("Permit#:", "App. Date", "Street Address", "Type", "Description", "Map", "Lot")
MILESTONES = ("Applied", "Approved", "Issued", "Final", "Expires")
TYPE = "New Residential Construction Permit"
DETACHED = re.compile(r"\b1 Production Detached Condo\b", re.I)
PLEX = re.compile(r"\b1 Production ([2-9])-Plex\b", re.I)
EXCLUDED = re.compile(r"\b(?:ADU|JADU|accessory|model|foundation.only|revision|remodel|alteration)\b", re.I)
REQUIRED_HIDDEN = {"Mode", "BOName", "FallBack", "ChildBOs", "utask", "RequestMode"}
NO_RESULTS = "Your search returned no records, please change your search criteria and try again."


class PermitPage(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.post_actions = []
        self.form_values = {}
        self.text = []
        self.rows = []
        self.open_rows = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "form" and values.get("method", "").casefold() == "post":
            self.post_actions.append(values.get("action", ""))
        elif tag == "input" and values.get("type", "").casefold() in {"hidden", "text", "submit"}:
            if "name" in values:
                self.form_values[values["name"]] = values.get("value", "")
        elif tag == "tr":
            self.open_rows.append([])
        elif tag in {"td", "th"} and self.open_rows:
            self.open_rows[-1].append(([], None))
        elif tag == "a" and self.open_rows and self.open_rows[-1]:
            href = values.get("href", "")
            if "PERMIT_ID=" in href:
                parts, _ = self.open_rows[-1][-1]
                self.open_rows[-1][-1] = (parts, href)

    def handle_endtag(self, tag):
        if tag == "tr" and self.open_rows:
            self.rows.append(tuple((" ".join(parts), link) for parts, link in self.open_rows.pop()))

    def handle_data(self, data):
        text = " ".join(data.split())
        if text:
            self.text.append(text)
            if self.open_rows and self.open_rows[-1]:
                self.open_rows[-1][-1][0].append(text)


def load_page(opener, url, fields=None):
    request = Request(url, data=urlencode(fields).encode() if fields is not None else None,
                      headers={"User-Agent": "Construction Intelligence public building permit collector"})
    with opener.open(request, timeout=20) as response:
        final = response.geturl()
        if response.headers.get_content_type() != "text/html":
            raise RuntimeError("Irvine permit request returned an unexpected content type")
        body = response.read(1_500_001)
        if len(body) > 1_500_000:
            raise RuntimeError("Irvine permit page exceeded the response limit")
        page = PermitPage(body.decode(response.headers.get_content_charset() or "cp1252"))
        if final != url:
            target = urlsplit(final)
            query = parse_qs(target.query)
            fallback = target._replace(query="", fragment="").geturl()
            known_empty = (
                url == RESULTS and fallback == BASE and not target.fragment
                and query.keys() == {"Build", "utask", "preserve"}
                and query["Build"] == ["PM.pmPermit.SearchForm"]
                and query["utask"] == ["normalview"] and NO_RESULTS in page.text
            )
            if not known_empty:
                raise RuntimeError("Irvine permit request returned an unexpected page")
        return page


def listing(page):
    headers = [tuple(value for value, _ in row) for row in page.rows]
    linked_rows = [row for row in page.rows if any(link for _, link in row)]
    if not linked_rows and NO_RESULTS in page.text:
        return []
    if headers.count(HEADERS) != 1 or not linked_rows:
        raise RuntimeError("Irvine permit results did not match the official listing layout")
    records = []
    for row in linked_rows:
        if len(row) != len(HEADERS):
            raise RuntimeError("Irvine permit row shape changed")
        (number, link), (_, _), (address, _), (work_type, _), (work, _), _, _ = row
        if not (PERMIT_NUMBER.fullmatch(number) and link and address and work_type == TYPE):
            raise RuntimeError("Irvine returned a missing or out-of-scope permit identifier")
        target = urlsplit(urljoin(BASE, link))
        base = urlsplit(BASE)
        if (target.scheme, target.netloc, target.path) != (base.scheme, base.netloc, base.path) or (
            target.fragment or not DETAIL_QUERY.fullmatch(target.query)
        ):
            raise RuntimeError("Irvine permit evidence link is outside the official detail route")
        records.append((number, address, work, target.geturl()))
    if len(records) != len({record[0] for record in records}):
        raise RuntimeError("Irvine returned duplicate official permit identifiers")
    return records


def classify(work):
    if EXCLUDED.search(work):
        return None
    if DETACHED.search(work):
        return "SINGLE_FAMILY", 1
    multi = PLEX.search(work)
    return ("MULTIFAMILY", int(multi[1])) if multi else None


def issued_date(page, number):
    values = [tuple(text for text, _ in row) for row in page.rows]
    headers = [i for i, row in enumerate(values) if row == MILESTONES]
    if (number not in page.text or len(headers) != 1 or headers[0] + 1 >= len(values)
            or len(values[headers[0] + 1]) != len(MILESTONES)):
        raise RuntimeError("Irvine permit detail did not confirm identity and issue fields")
    facts = tuple(zip(page.text, page.text[1:]))
    if ("Status", "issued") not in facts or ("Type", TYPE) not in facts:
        raise RuntimeError("Irvine permit detail did not confirm issued status and type")
    return datetime.strptime(values[headers[0] + 1][2], DATE_FORMAT).date()


def read_irvine(config, start, end):
    if config["source_url"] != SEARCH:
        raise ValueError("Unexpected official Irvine permit search configuration")
    opener = build_opener(HTTPCookieProcessor(CookieJar()))
    search = load_page(opener, SEARCH)
    if ([urljoin(BASE, target) for target in search.post_actions] != [RESULTS]
            or not REQUIRED_HIDDEN <= search.form_values.keys()):
        raise RuntimeError("Irvine public permit search form changed")
    records = []
    seen = set()
    while start <= end:
        stop = min(end, start + timedelta(days=14))
        fields = {
            **search.form_values, "Mine": "N", "pmPermit..ISSUE_DATE": f"{start:{DATE_FORMAT}}..{stop:{DATE_FORMAT}}",
            "pmPermit..PERMIT_TYPE_CODE": "rbp", "pmPermit..APPROVAL_STATE": "issued",
        }
        for number, address, work, detail in listing(load_page(opener, RESULTS, fields)):
            if number in seen:
                raise RuntimeError("Irvine permit identifier appeared in multiple issuance windows")
            seen.add(number)
            scope = classify(work)
            if scope is None:
                continue
            issued = issued_date(load_page(opener, detail), number)
            if not start <= issued <= stop:
                raise RuntimeError("Irvine permit issue date is outside the requested civil window")
            permit_class, units = scope
            records.append(({
                "permit_number": number, "issue_date": issued.isoformat(), "address": address,
                "description": work, "permit_type": TYPE, "status": "issued",
                "category": permit_class, "units": units,
            }, SEARCH))
        start = stop + timedelta(days=1)
    return records
