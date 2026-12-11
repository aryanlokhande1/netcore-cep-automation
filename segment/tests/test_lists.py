"""Lists page states and name check. Browser tests use a fixture shaped like the captured DOM."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from segment import payload  # noqa: E402
from segment.lists import ListsPage, ListsPageError, ListsState, name_verdict, state_from  # noqa: E402
from segment.ui import Ui  # noqa: E402

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

LONG = "A very long list name that Netcore shortens"
ROOT = "https://tenant.test/admin/index.php"
PAGE = """<nxt-lists-listing style="display:block"><div class="nxt-listing-title">Lists (0)</div>
<span data-sit="contact-lists-search-open" onclick="s.style.display='block'">o</span>
<input id="s" data-sit="contact-lists-search" style="display:none" onkeydown="if(event.key==='Enter')load(this.value)">
<button id="create_campaign">Default (Ungroup list)</button>
<button id="create_campaign" onclick="f.style.display='block'">Create new</button>
<nxt-data-table><table><tbody></tbody></table><div class="nxt-no-data" style="display:none">No results</div></nxt-data-table>
</nxt-lists-listing>
<nxt-create-list id="f" style="display:none"><a class="nxt-close" onclick="f.style.display='none'">x</a>
<input data-sit="lname" oninput="save_filter.disabled=!this.value"><input data-sit="description">
<button id="save_filter" disabled onclick="document.title='SUBMITTED'">SAVE</button></nxt-create-list>
<script>
async function load(q) {
  const d = await (await fetch('/alldata/lists/get_list', {method: 'POST', body: q})).json();
  document.querySelector('.nxt-listing-title').textContent = `Lists (${d.total})`;
  document.querySelector('tbody').innerHTML = d.names.map(n => `<tr><td><div class="nxt-list-split-title"><span id="name">${
    n.length > 30 ? n.slice(0, 30) + '<b>...</b>' : n}</span></div></td></tr>`).join('');
  document.querySelector('.nxt-no-data').style.display = d.total ? 'none' : 'block';
}
load('');
</script>"""


class PureTests(unittest.TestCase):
    def test_states(self):
        self.assertEqual(state_from("Lists (11,795)", ["a"], False), ListsState(11795, ("a",), False))
        self.assertEqual(state_from("Lists (0)", [], True), ListsState(0, (), True))
        for title, names, empty in (("Lists", ["a"], False), ("Lists (0)", [], False), ("Lists (1)", [], True),
                                    ("Lists (1)", ["a", "b"], False), ("Lists (3)", [], False)):
            self.assertIsNone(state_from(title, names, empty), (title, names, empty))

    def test_name_verdicts(self):
        cases = (
            (ListsState(0, (), True), "Test", "absent"),
            (ListsState(1, ("test",), False), "Test", "exists"),
            (ListsState(1, ("Test 2",), False), "Test", "absent"),
            (ListsState(1, (LONG[:30] + "...",), False), LONG, "possible"),
            (ListsState(1, (LONG[:30] + "...",), False), "Another list", "absent"),
            (ListsState(25, ("Test 2",) * 10, False), "Test", "inconclusive"),
            (ListsState(25, ("Test",) + ("Test 2",) * 9, False), "Test", "exists"),
        )
        for state, name, expected in cases:
            self.assertEqual(name_verdict(state, name), expected, (state, name))

    def test_session_a_entries_have_selectors(self):
        self.assertEqual([k for k in Ui().missing() if k.startswith(("lists_", "create_", "list_"))], [])

    def test_list_name_follows_the_netcore_rule(self):
        for name in ("Attributics test 2026-12-10", "A & B_c"):
            self.assertTrue(payload.LIST_NAME.match(name), name)
        for name in ("a.b", "a(b)", " a", "x" * 101):
            self.assertFalse(payload.LIST_NAME.match(name), name)


@unittest.skipIf(sync_playwright is None, "Playwright is not installed")
class FixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        cls.addClassCleanup(cls.playwright.stop)
        cls.browser = cls.playwright.chromium.launch(headless=True)
        cls.addClassCleanup(cls.browser.close)

    def lists(self, existing):
        context = self.browser.new_context()
        self.addCleanup(context.close)

        def serve(route):
            if "get_list" not in route.request.url:
                return route.fulfill(content_type="text/html", body=PAGE)
            q = (route.request.post_data or "").lower()
            found = [n for n in existing if q in n.lower()]
            route.fulfill(json={"total": len(found), "names": found[:10]})
        context.route("**/*", serve)
        page = ListsPage(context.new_page(), Ui(), ROOT, timeout=5_000)
        page.open()
        return page

    def test_name_checks(self):
        existing = [f"Other {i}" for i in range(12)] + ["Test", LONG]
        for name, expected in (("New name", "absent"), ("test", "exists"), (LONG, "possible"), ("Other", "inconclusive")):
            self.assertEqual(self.lists(existing).check_name(name), expected, name)

    def test_search_that_changes_nothing_is_an_error(self):
        with self.assertRaisesRegex(ListsPageError, "narrow"):
            self.lists(["Other 1", "Other 2"]).check_name("Other")

    def test_create_form_is_filled_but_not_submitted(self):
        lists = self.lists(["Other"])
        lists.open_create_form()
        lists.fill_create_form("New name", "About it")
        self.assertTrue(lists.ui.one(lists.page, "create_list_submit").is_enabled())
        lists.close_create_form()
        self.assertNotEqual(lists.page.title(), "SUBMITTED")


if __name__ == "__main__":
    unittest.main()
