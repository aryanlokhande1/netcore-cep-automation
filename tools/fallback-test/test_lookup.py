"""Offline test of lookup.inspect_list against local list pages (no Netcore, no network).

In the offline container, with the script engine's Playwright:
  sudo -E docker compose -f compose.yaml run --rm -T -v "$PWD/tools/fallback-test:/t:ro" -w /t offline \
    netcore-xvfb /opt/venv/script/bin/python -m unittest -v test_lookup
"""
import unittest

from playwright.sync_api import sync_playwright

from lookup import inspect_list

NAME = "Fallback test whatsapp run 3 141214"
ROWS = [("Other campaign", "101", "Active"), (NAME, "4242", "Draft"), ("Third", "99", "Scheduled")]

FILTER_JS = """<script>
function filterRows(q){document.querySelectorAll('tbody tr').forEach(r=>{
  r.style.display = r.cells[0].innerText.includes(q) ? '' : 'none';});
  document.getElementById('empty').style.display =
    [...document.querySelectorAll('tbody tr')].some(r=>r.style.display!=='none') ? 'none' : '';}
</script>"""


def table(rows, hidden=False):
    body = "".join(f"<tr><td><a href='#'>{n}</a></td><td>{i}</td><td>{s}</td><td><button>Edit</button></td></tr>"
                   for n, i, s in rows)
    style = " style='display:none'" if hidden else ""
    return (f"<table><thead><tr><th>Campaign name</th><th>Campaign ID</th><th>Status</th><th>Actions</th></tr></thead>"
            f"<tbody>{body}</tbody></table><p id='empty' style='display:none'>No campaigns found</p>"
            f"<div{style}></div>")


def page_with(search, rows):
    return f"<html><body><main><h1>Campaigns</h1><button>CREATE</button>{search}{table(rows)}</main>{FILTER_JS}</body></html>"


VISIBLE_SEARCH = ("<input placeholder='Search campaigns' "
                  "onkeydown=\"if(event.key==='Enter')setTimeout(()=>filterRows(this.value),300)\">")
ICON_SEARCH = ("<button onclick=\"document.getElementById('q').style.display=''\"><mat-icon>search</mat-icon></button>"
               "<input id='q' style='display:none' placeholder='Type to search' "
               "onkeydown=\"if(event.key==='Enter')filterRows(this.value)\">")


class InspectList(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()

    def run_on(self, html):
        page = self.browser.new_page()
        page.set_content(html)
        try:
            return inspect_list(page, NAME, settle=3, search_wait=4)
        finally:
            page.close()

    def test_found_on_the_first_page_without_searching(self):
        report = self.run_on(page_with("", ROWS))
        self.assertEqual((report["exact_matches"], report["search"], report["found_on"]), (1, "not_needed", "first_page"))
        match = report["matches"][0]
        self.assertEqual(dict(zip(match["headers"], match["cells"]))["Campaign ID"], "4242")
        self.assertEqual(dict(zip(match["headers"], match["cells"]))["Status"], "Draft")

    def test_found_through_a_visible_search_field(self):
        many = [(f"Campaign {n}", str(n), "Active") for n in range(5)]
        html = page_with(VISIBLE_SEARCH, many).replace("</tbody>", f"<tr style='display:none'><td>{NAME}</td>"
                                                                   "<td>4242</td><td>Draft</td></tr></tbody>")
        html = html.replace("r.style.display = r.cells[0].innerText.includes(q) ? '' : 'none';",
                            "r.style.display = r.cells[0].innerText.includes(q) ? 'table-row' : 'none';")
        report = self.run_on(html)
        self.assertEqual((report["exact_matches"], report["search"], report["found_on"]), (1, "typed", "search"))
        self.assertTrue(report["search_value_kept"])
        self.assertEqual(report["search_fields"]["basis"], "search_label")

    def test_search_revealed_by_its_icon(self):
        html = page_with(ICON_SEARCH, [("Other", "1", "Active")]).replace(
            "</tbody>", f"<tr style='display:none'><td>{NAME}</td><td>4242</td><td>Draft</td></tr></tbody>")
        html = html.replace("r.style.display = r.cells[0].innerText.includes(q) ? '' : 'none';",
                            "r.style.display = r.cells[0].innerText.includes(q) ? 'table-row' : 'none';")
        report = self.run_on(html)
        self.assertEqual(report["search_triggers"], 1)
        self.assertEqual((report["exact_matches"], report["found_on"]), (1, "search"))

    def test_not_found_by_search_is_reported_with_the_page_shape(self):
        report = self.run_on(page_with(VISIBLE_SEARCH, [("Other", "1", "Active")]))
        self.assertEqual((report["exact_matches"], report["search"]), (0, "typed"))
        self.assertTrue(report["after_search"]["no_results"])
        self.assertIn("shape", report)

    def test_no_search_field_reports_the_shape_and_types_nothing(self):
        report = self.run_on(page_with("<input placeholder='Date from'><input placeholder='Date to'>",
                                       [("Other", "1", "Active")]))
        self.assertEqual(report["search"], "no_unique_field")
        self.assertEqual(report["shape"]["headings"], ["Campaigns"])
        self.assertIn("CREATE", report["shape"]["buttons"])
        self.assertNotIn("Edit", report["shape"]["buttons"])           # row actions are not page labels
        self.assertEqual(report["search_fields"]["inputs"], ["Date from", "Date to"])

    def test_a_similar_name_is_not_a_match(self):
        report = self.run_on(page_with("", [(NAME + " copy", "7", "Draft")]))
        self.assertEqual(report["exact_matches"], 0)

    def test_without_search_the_drafts_tab_is_paged_with_the_lists_own_control(self):
        pages = [[(f"Draft {p}-{n}", str(p * 10 + n), "Draft") for n in range(3)] for p in range(3)]
        pages[2][1] = (NAME, "4242", "Draft")
        html = ("<html><body><main><h1>Campaigns</h1><div role=tablist>"
                "<div role=tab aria-selected=true onclick=\"show(-1)\">All (9)</div>"
                "<div role=tab aria-selected=false onclick=\"show(0)\">Drafts (9)</div></div>"
                "<input><input>"
                "<table><thead><tr><th>Name</th><th>ID</th><th>Status</th></tr></thead><tbody id=b>"
                "<tr><td>Sent one</td><td>1</td><td>Sent</td></tr></tbody></table>"
                "<button aria-label='Next page' id=next onclick='show(cur+1)'>&gt;</button></main><script>"
                "const pages=" + __import__("json").dumps(pages) + ";let cur=-1;"
                "function show(i){if(i>=pages.length)return;cur=i;document.getElementById('b').innerHTML="
                "pages[i].map(r=>'<tr><td>'+r[0]+'</td><td>'+r[1]+'</td><td>'+r[2]+'</td></tr>').join('');"
                "document.getElementById('next').disabled=(i===pages.length-1);}"
                "</script></body></html>")
        report = self.run_on(html)
        self.assertEqual(report["search"], "no_unique_field")
        self.assertEqual((report["exact_matches"], report["found_on"]), (1, "drafts_page_3"))
        cells = dict(zip(report["matches"][0]["headers"], report["matches"][0]["cells"]))
        self.assertEqual((cells["ID"], cells["Status"]), ("4242", "Draft"))
        self.assertEqual(len(report["row_shape"]), 3)            # cell kinds only, never their text
        self.assertEqual(report["row_shape"][2], "status:sent")
        self.assertNotIn("Sent one", str(report["row_shape"]))

    def test_drafts_paging_stops_at_the_last_page_and_says_so(self):
        html = page_with("", [("Other", "1", "Active")]).replace(
            "<h1>Campaigns</h1>", "<h1>Campaigns</h1><div role=tab aria-selected=true>Drafts (1)</div>")
        report = self.run_on(html)
        self.assertEqual(report["exact_matches"], 0)
        self.assertEqual(report["drafts_pages_read"], 1)
        self.assertEqual(report["pager"]["count"], 0)
        self.assertIn("shape", report)

    def overlaid_drafts(self):
        return ("<html><body><main><h1>Campaigns</h1>"
                "<div role=tab aria-selected=true>All (1)</div>"
                "<div role=tab aria-selected=false onclick=\"document.getElementById('b').innerHTML="
                "'<tr><td>" + NAME + "</td><td>4242</td><td>Draft</td></tr>'\">Drafts (1)</div>"
                "<table><thead><tr><th>Name</th><th>ID</th><th>Status</th></tr></thead><tbody id=b>"
                "<tr><td>Sent one</td><td>1</td><td>Sent</td></tr></tbody></table></main>"
                "<div id=ov style='position:fixed;inset:0;background:#0004'>Action required</div></body></html>")

    def test_a_popup_over_the_drafts_tab_is_dismissed_and_the_click_retried(self):
        page = self.browser.new_page()
        page.set_content(self.overlaid_drafts())
        dismissed = []

        def dismiss():
            dismissed.append(page.evaluate("() => !!document.getElementById('ov')"))
            page.evaluate("() => document.getElementById('ov')?.remove()")
        try:
            report = inspect_list(page, NAME, settle=3, search_wait=4, dismiss=dismiss)
        finally:
            page.close()
        self.assertEqual((report["exact_matches"], report["found_on"], report["step"]), (1, "drafts_page_1", "done"))
        self.assertIn(True, dismissed)

    def test_a_tab_still_covered_gets_its_click_event_and_the_switch_is_confirmed(self):
        page = self.browser.new_page()
        page.set_content(self.overlaid_drafts())
        report = {}
        try:
            inspect_list(page, NAME, settle=3, search_wait=4, report=report, dismiss=lambda: None)
        finally:
            page.close()
        self.assertEqual((report["exact_matches"], report["found_on"], report["dispatched_clicks"]),
                         (1, "drafts_page_1", 1))
        self.assertEqual(report["blocked"], ["intercepted:div#ov", "intercepted:div#ov"])
        self.assertTrue(report["drafts_rows_changed"])

    def test_a_tab_that_does_not_switch_is_reported_not_read(self):
        page = self.browser.new_page()
        page.set_content(self.overlaid_drafts().replace("onclick=", "data-x="))
        report = {}
        try:
            inspect_list(page, NAME, settle=3, search_wait=4, report=report, dismiss=lambda: None)
        finally:
            page.close()
        self.assertEqual((report["drafts_tab_selected"], report["exact_matches"]), (False, 0))
        self.assertNotIn("drafts_pages_read", report)

    def test_the_dropped_events_notice_is_closed_with_its_own_button(self):
        from lookup import dismiss_known
        page = self.browser.new_page()
        page.set_content("<div id=n><h2>Action required: Dropped events detected</h2>"
                         "<button onclick=\"document.getElementById('n').remove()\">DISMISS</button></div>")
        try:
            self.assertTrue(dismiss_known(page))
            self.assertEqual(page.locator("#n").count(), 0)
            self.assertFalse(dismiss_known(page))
        finally:
            page.close()

if __name__ == "__main__":
    unittest.main()
