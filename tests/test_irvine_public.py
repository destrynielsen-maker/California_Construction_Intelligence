from datetime import date
from email.message import Message
import html
from pathlib import Path
from unittest import TestCase
from unittest.mock import MagicMock, patch

import collect
import irvine_public as irvine


CONFIG = next(
    source for source in collect.load_json(Path(__file__).resolve().parents[1] / "source.json", {})["additional_sources"]
    if source["issuer"] == "Irvine"
)


def line(values):
    return "<tr>" + "".join("<td>" + value + "</td>" for value in values) + "</tr>"


def search_result(number, internal_id, description):
    permalink = f"Default.asp?Build=PM.pmPermit.MainTab&SetKey=ESMPRMTR.PERMIT_ID={internal_id}"
    data = (
        f'<a href="{html.escape(permalink)}">{number}</a>',
        "11/01/2026", "1 Example St", irvine.TYPE, description, "1", "2",
    )
    return irvine.PermitPage("<table>" + line(irvine.HEADERS) + line(data) + "</table>")


def detail(number, issue, status="issued"):
    dates = ("11/01/2026", "11/02/2026", issue, "", "11/30/2027")
    return irvine.PermitPage(
        "<h1>" + number + "</h1><table>" + line(irvine.MILESTONES) + line(dates) +
        line(("Type", irvine.TYPE)) + line(("Status", status)) + "</table>"
    )


class IrvinePublicTests(TestCase):
    @patch("irvine_public.load_page")
    def test_two_guest_windows_read_exact_issue_dates_from_detail(self, fetch):
        hidden = "".join(
            f'<input type="hidden" name="{key}" value="">'
            for key in irvine.REQUIRED_HIDDEN
        )
        form = irvine.PermitPage(
            '<form method="post" action="Default.asp?Build=PM.pmPermit.ResultsList">' + hidden + '</form>'
        )
        first, second = "00979252-RBP", "00996470-RBP"
        fetch.side_effect = [
            form, search_result(first, 1018435, "Alder Phase 4. 1 Production Detached Condo."),
            detail(first, "11/19/2026"),
            search_result(second, 1036816, "Elm Phase 9. 1 Production 5-Plex."),
            detail(second, "11/30/2026"),
        ]
        start, end = date(2026, 11, 6), date(2026, 12, 5)
        rows = collect.pull(CONFIG, start, end, collect.source_timezone(CONFIG))
        collect.check_controls(CONFIG, rows, start, end)
        self.assertEqual([row["issue_date"] for row in rows.values()],
                         ["2026-11-19", "2026-11-30"])
        self.assertEqual([row["units"] for row in rows.values()], [1, 5])
        self.assertEqual(list(rows), ["CA:IRVINE:" + first, "CA:IRVINE:" + second])
        self.assertEqual(fetch.call_args_list[1].args[2]["pmPermit..ISSUE_DATE"],
                         "11/06/2026..11/20/2026")
        self.assertEqual(fetch.call_args_list[3].args[2]["pmPermit..ISSUE_DATE"],
                         "11/21/2026..12/05/2026")
        self.assertTrue(all(row["source_url"] == irvine.SEARCH for row in rows.values()))

    def test_exclusions_and_nonissued_detail_fail(self):
        for description in (
            "1 Production Detached Condo - model only", "Detached 1-story ADU",
            "1 Production 5-Plex revision", "1 Production Detached Condo foundation-only",
            "Detached house not in source-defined first coverage",
        ):
            with self.subTest(description=description):
                self.assertIsNone(irvine.classify(description))
        with self.assertRaisesRegex(RuntimeError, "did not confirm issued"):
            irvine.issued_date(detail("00996470-RBP", "11/30/2026", "pending"), "00996470-RBP")
        with self.assertRaisesRegex(RuntimeError, "did not confirm identity"):
            irvine.issued_date(detail("00996470-RBP", "11/30/2026"), "00979252-RBP")
        with self.assertRaisesRegex(RuntimeError, "did not match"):
            irvine.listing(irvine.PermitPage("<p>Please sign in</p>"))


    def test_city_empty_search_is_distinct_from_error_redirect(self):
        opener = MagicMock()
        page = opener.open.return_value.__enter__.return_value
        page.headers = Message()
        page.headers["Content-Type"] = "text/html"
        page.geturl.return_value = irvine.SEARCH + "&preserve=1"
        page.read.return_value = f"<p>{irvine.NO_RESULTS}</p>".encode()
        self.assertEqual(irvine.listing(irvine.load_page(opener, irvine.RESULTS, {})), [])
        page.read.return_value = b"<p>Your search returned too many records.</p>"
        with self.assertRaisesRegex(RuntimeError, "unexpected page"):
            irvine.load_page(opener, irvine.RESULTS, {})
