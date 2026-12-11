"""Lists page and create-list form: page states, exact-name check and form filling.

Selectors come from segment/ui.py (captures 002 to 005 of session 20261210-053344). Nothing here
writes to Netcore: the create form is filled and verified, never submitted.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from time import monotonic

TITLE = re.compile(r"^Lists\s*\(([\d,]+)\)$", re.IGNORECASE)
ELLIPSIS = re.compile(r"\s*(?:\.\.\.|…)$")
LIST_API = "/alldata/lists/get_list"       # the request that fills the table, also after a search
POLL_MS = 500

ABSENT, EXISTS, POSSIBLE, INCONCLUSIVE = "absent", "exists", "possible", "inconclusive"


class ListsPageError(RuntimeError):
    """The page is not in a known state. Nothing was written; messages hold no list names."""


@dataclass(frozen=True)
class ListsState:
    total: int                  # N of "Lists (N)": all results, not only the rows on this page
    names: tuple                # names as shown on this page
    empty: bool                 # the "no results" panel is shown


def state_from(title: str, names, empty: bool) -> ListsState | None:
    """A consistent state, or None while the page is still loading."""
    match = TITLE.match(" ".join(title.split()))
    if not match:
        return None
    total = int(match[1].replace(",", ""))
    names = tuple(" ".join(n.split()) for n in names)
    if empty != (total == 0) or bool(names) != (total > 0) or len(names) > total:
        return None
    return ListsState(total, names, empty)


def name_verdict(state: ListsState, name: str) -> str:
    """Whether a list called name exists, from the result of searching for it.

    Names are compared without case. Netcore shows long names as their first 30 characters plus
    "...", so a shortened row that begins like name is only "possible". More results than the page
    shows is "inconclusive". Only "absent" allows a create."""
    wanted = name.casefold()
    if wanted in (shown.casefold() for shown in state.names):
        return EXISTS
    for shown in state.names:
        short = ELLIPSIS.sub("", shown)
        if short != shown and wanted.startswith(short.casefold()):
            return POSSIBLE
    return ABSENT if len(state.names) == state.total else INCONCLUSIVE


class ListsPage:
    def __init__(self, page, ui, tenant_root: str, timeout: int = 15_000) -> None:
        self.page, self.ui, self.timeout = page, ui, timeout
        self.url = tenant_root + ui.route("lists_page_route")

    def _read(self) -> ListsState | None:
        ui, page = self.ui, self.page
        titles = ui.all_visible(page, "lists_title")
        if len(titles) != 1:
            return None
        names = [row.inner_text() for row in ui.all_visible(page, "lists_row_name")]
        return state_from(titles[0].inner_text(), names, bool(ui.all_visible(page, "lists_empty")))

    def settled(self) -> ListsState:
        """The same consistent state on two consecutive reads."""
        deadline, last = monotonic() + self.timeout / 1000, None
        while monotonic() < deadline:
            state = self._read()
            if state is not None and state == last:
                return state
            last = state
            self.page.wait_for_timeout(POLL_MS)
        raise ListsPageError("the lists page did not settle in a known state")

    def open(self) -> ListsState:
        self.page.goto(self.url, wait_until="domcontentloaded")
        self.ui.wait_one(self.page, "lists_page_ready", self.timeout)
        if self.page.url.split("?")[0].split("#")[0] != self.url:
            raise ListsPageError("the lists route redirected elsewhere (session or tenant?)")
        return self.settled()

    def search(self, name: str) -> ListsState:
        """Search for name and return the result. The table must have been reloaded by the server."""
        ui, page = self.ui, self.page
        before = self.settled()
        if not ui.all_visible(page, "lists_search_input"):
            ui.one(page, "lists_search_open").click()
        field = ui.wait_one(page, "lists_search_input", self.timeout)
        field.fill(name)
        with page.expect_response(lambda r: r.url.split("?")[0].endswith(LIST_API), timeout=self.timeout) as info:
            field.press("Enter")
        if not info.value.ok:
            raise ListsPageError("the list search request failed")
        page.wait_for_timeout(POLL_MS)
        state = self.settled()
        if field.input_value() != name:
            raise ListsPageError("the search field does not hold the list name")
        if state.total >= before.total:
            raise ListsPageError("the search did not narrow the list table")
        return state

    def check_name(self, name: str) -> str:
        return name_verdict(self.search(name), name)

    def row_ids(self, name: str) -> list:
        """The number in the row menu id (more_vert_<list ID>) of each row called name."""
        ids = []
        for shown in self.ui.all_visible(self.page, "lists_row_name"):
            if " ".join(shown.inner_text().split()).casefold() == name.casefold():
                menus = shown.locator("xpath=ancestor::tr[1]").locator('button[id^="more_vert_"]').all()
                ids += [(menu.get_attribute("id") or "").removeprefix("more_vert_") for menu in menus]
        return ids

    def open_create_form(self):
        ui, page = self.ui, self.page
        ui.one(page, "create_list_button").click()
        form = ui.wait_one(page, "create_list_form", self.timeout)
        field = ui.wait_one(page, "list_name_input", self.timeout)
        if field.input_value() or ui.one(page, "create_list_submit").is_enabled():
            raise ListsPageError("the create-list form did not open empty")
        return form

    def fill_create_form(self, name: str, description: str = "") -> None:
        """Fill and verify the form; the submit button ends up enabled but is not clicked."""
        ui, page = self.ui, self.page
        for key, value in (("list_name_input", name), ("list_description_input", description)):
            if value:
                field = ui.one(page, key)
                field.fill(value)
                if field.input_value() != value:
                    raise ListsPageError(f"'{key}' does not hold the value typed into it")
        submit, deadline = ui.one(page, "create_list_submit"), monotonic() + self.timeout / 1000
        while not submit.is_enabled():
            if monotonic() > deadline:
                raise ListsPageError("Netcore did not accept the list name (submit stayed disabled)")
            page.wait_for_timeout(POLL_MS)

    def close_create_form(self) -> None:
        self.ui.one(self.page, "create_list_close").click()
        self.ui.locator(self.page, "create_list_form").wait_for(state="hidden", timeout=self.timeout)
