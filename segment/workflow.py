"""The browser workflow: create one list and submit one CSV upload to it.

Runs on a signed-in page (the script engine's login). Page transitions and selectors are those of
exploratory sessions 20261210-053344 and 20261210-060804 (segment/ui.py).

Four operations change data in Netcore, each dispatched once and never repeated:

    create.submit   creates the list                     POST lists/create_list
    upload.file     sends the file when it is chosen     POST contacts/upload_contacts
    upload.next     saves the upload's options           POST contacts/save_contacts_attributes
    submit.click    submits the upload request           POST contacts/save_attribute_map

Each must be answered by its request and then shown by the page. If not, the outcome is uncertain
(UncertainOutcome): it may have happened. Once submit.click is verified the upload is accepted, so
what follows (IDs, DONE, the list lookup) can only add warnings.

Nothing here publishes, activates or sends anything.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from time import monotonic
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import Error, expect

from segment import engine  # noqa: F401  (makes the engine modules importable)
import netcore  # noqa: E402
from campaign import StageError, UncertainOutcome  # noqa: E402

from segment.csv_check import COLUMNS
from segment.lists import ABSENT, EXISTS, POSSIBLE, POLL_MS, ListsPage, ListsPageError
from segment.ui import UiAmbiguous

CREATE_API = "/alldata/lists/create_list"
UPLOAD_API = "/contacts/upload_contacts"
OPTIONS_API = "/contacts/save_contacts_attributes"
SUBMIT_API = "/contacts/save_attribute_map"
WRITE_TIMEOUT = 60_000
LIST_ID = re.compile(r"\d{1,20}")
# What a step can raise. Uncertain outcomes are StageErrors too.
STEP_ERRORS = (Error, AssertionError, StageError, ListsPageError, UiAmbiguous)


class ListConflict(StageError):
    """A list with the requested name exists, or may exist. Nothing was written."""


@dataclass
class Outcome:
    """What the run established, for the result document. Holds no contact data."""
    existing_list_check: str | None = None
    list_ids: dict = field(default_factory=dict)        # source -> {"status", "id"}
    request_id: str | None = None
    request_id_status: str = "not_reached"
    mapping: dict | None = None
    list_found_after: bool | None = None
    warnings: list = field(default_factory=list)

    def observe_list_id(self, source: str, values) -> None:
        values = list(dict.fromkeys(values))
        if not values:
            entry = {"status": "not_found", "id": None}
        elif len(values) > 1:
            entry = {"status": "ambiguous", "id": None}
        elif not LIST_ID.fullmatch(values[0]):
            entry = {"status": "invalid", "id": None}
        else:
            entry = {"status": "observed", "id": values[0]}
        self.list_ids[source] = entry

    def list_id(self) -> tuple[str | None, str]:
        """(id, status): verified (two sources agree) | observed (one) | conflict | not_found."""
        seen = [e["id"] for e in self.list_ids.values() if e["status"] == "observed"]
        if len(set(seen)) > 1:
            return None, "conflict"
        if not seen:
            return None, "not_found"
        return seen[0], "verified" if len(seen) > 1 else "observed"


class SegmentWorkflow:
    def __init__(self, page, ui, payload: dict, csv_path: Path, progress, outcome: Outcome,
                 timeout: int | None = None, write_timeout: int = WRITE_TIMEOUT) -> None:
        self.page, self.ui, self.payload, self.csv_path = page, ui, payload, csv_path
        self.progress, self.outcome = progress, outcome
        self.timeout = timeout or netcore.UI_TIMEOUT
        self.write_timeout = write_timeout
        self.name = payload["list_name"]
        self.lists = ListsPage(page, ui, netcore.TENANT_ROOT, self.timeout)

    def run(self, stop_after: str) -> None:
        self.check_name()
        if stop_after == "lists":
            return
        self.create_list()
        self.upload_file()
        self.map_and_submit()
        self.confirm()

    # Building blocks

    def _wait(self, key: str):
        return self.ui.wait_one(self.page, key, self.timeout)

    def _server_write(self, action: str, api: str, dispatch, verify) -> None:
        """One dispatch that changes data in Netcore. Any error from here on means it may have
        happened: it is reported as uncertain and never retried."""
        def answers(response) -> bool:
            return response.request.method == "POST" and urlsplit(response.url).path.endswith(api)

        try:
            with self.page.expect_response(answers, timeout=self.write_timeout) as info:
                with self.progress.action(action, "server"):
                    dispatch()
            if not info.value.ok:
                raise StageError(f"Netcore answered HTTP {info.value.status}")
            verify()
        except STEP_ERRORS as exc:
            detail = str(exc) if isinstance(exc, (StageError, UiAmbiguous, ListsPageError)) else type(exc).__name__
            raise UncertainOutcome(f"{action} could not be verified ({detail})") from None

    def _next_step(self):
        """NEXT STEP, checked to be that button, enabled and clickable."""
        button = self._wait("next_step")
        expect(button).to_have_text(re.compile(r"^\s*next step\s*$", re.IGNORECASE), timeout=self.timeout)
        expect(button).to_be_enabled(timeout=self.timeout)
        button.click(trial=True)
        return button

    def _choose(self, key: str, facts: dict) -> None:
        option = self._wait(key)
        radio = option.locator('input[type="radio"]')
        if radio.is_checked():
            facts["action"] = "already selected"
        else:
            with self.progress.action(f"choose_{key}", "form"):
                option.locator("label").click()
            facts["action"] = "selected"
        expect(radio).to_be_checked(timeout=self.timeout)

    # Stages

    def check_name(self) -> None:
        with self.progress.step("open the lists page", op="lists.open"):
            self.lists.open()
        with self.progress.step("check that the list name is unused", op="lists.reconcile") as facts:
            verdict = self.lists.check_name(self.name)
            facts["verdict"] = self.outcome.existing_list_check = verdict
            if verdict in (EXISTS, POSSIBLE):
                raise ListConflict("a list with this name already exists" if verdict == EXISTS else
                                   "a list whose shortened name matches may already exist")
            if verdict != ABSENT:
                raise StageError("the search shows more lists than the page does; the name check is inconclusive")

    def create_list(self) -> None:
        progress, page = self.progress, self.page
        with progress.step("open the create-list form", op="create.open"):
            self.lists.open()                       # also clears the search
            self.lists.open_create_form()
        with progress.step("enter the list name", op="create.name"):
            with progress.action("fill_create_form", "form"):
                self.lists.fill_create_form(self.name, self.payload.get("list_description", ""))
        with progress.step("create the list", op="create.submit"):
            submit = self.ui.one(page, "create_list_submit")
            submit.click(trial=True)
            self._server_write("click_save_and_add_contact", CREATE_API, submit.click,
                               lambda: self._wait("add_contacts_form"))

    def upload_file(self) -> None:
        progress, page, ui = self.progress, self.page, self.ui
        with progress.step("choose Identified contacts", op="upload.identified") as facts:
            self._choose("identified_option", facts)
        with progress.step("choose Bulk upload", op="upload.bulk_upload") as facts:
            self._choose("bulk_upload_option", facts)
        with progress.step("open the upload page", op="upload.open"):
            button = self._wait("add_contacts_next")
            with progress.action("click_next", "navigation"):
                button.click()
            self._wait_for_route("upload_page_route")
            self._wait("upload_form")
            self.outcome.observe_list_id("upload_page_url", parse_qs(urlsplit(page.url).query).get("list_id", []))
        with progress.step("upload the CSV file", op="upload.file"):
            chooser = ui.only(page, "file_input")
            next_step = self._wait("next_step")
            expect(next_step).to_be_disabled(timeout=self.timeout)

            def accepted() -> None:
                expect(self._wait("uploaded_file_ready")).to_have_text(self.csv_path.name, timeout=self.timeout)
                expect(next_step).to_be_enabled(timeout=self.timeout)
            self._server_write("choose_csv_file", UPLOAD_API,
                               lambda: chooser.set_input_files(str(self.csv_path)), accepted)
        with progress.step("set Fix typos", op="upload.fix_typos") as facts:
            toggle, wanted = self._wait("fix_typos_toggle"), str(self.payload["fix_typos"]).lower()
            facts["action"] = "unchanged"
            if toggle.get_attribute("aria-checked") != wanted:
                with progress.action("toggle_fix_typos", "form"):
                    toggle.click()
                facts["action"] = "changed"
            expect(toggle).to_have_attribute("aria-checked", wanted, timeout=self.timeout)
        with progress.step("check that the upload goes into the new list only", op="upload.verify_list"):
            chip = self._wait("upload_selected_list")       # exactly one
            if " ".join(chip.inner_text().split()) != self.name:
                raise StageError("the selected list is not the list that was created")

    def map_and_submit(self) -> None:
        progress = self.progress
        with progress.step("open the attribute mapping", op="upload.next"):
            button = self._next_step()

            def mapping_shown() -> None:
                self._wait("mapping_tab_active")
                self._wait("mapping_form")
            self._server_write("click_next_step_to_mapping", OPTIONS_API, button.click, mapping_shown)
        with progress.step("check the attribute mapping", op="mapping.verify"):
            self._verify_mapping()
        with progress.step("submit the upload request", op="submit.click"):
            self._wait("mapping_tab_active")
            button = self._next_step()

            def accepted() -> None:
                self._wait("status_tab_active")
                self._wait("confirmation_heading")
            self._server_write("click_next_step_to_submit", SUBMIT_API, button.click, accepted)

    def _read_mapping(self) -> dict | None:
        """{column: (attribute, default value)}, or None while the table is incomplete."""
        rows = self.ui.all_visible(self.page, "mapping_rows")
        table: dict = {}
        for row in rows:
            column = " ".join(self.ui.only(self.page, "mapping_column", row).inner_text().split())
            try:
                attribute = self.ui.only(self.page, "mapping_attribute", row).input_value().strip()
            except UiAmbiguous:
                return None                     # still rendering
            defaults = self.ui.locator(self.page, "mapping_default", row).all()
            table[column] = (attribute, defaults[0].input_value().strip() if defaults else "")
        return table if len(table) == len(rows) and tuple(table) == COLUMNS else None

    def _verify_mapping(self) -> None:
        """The table must show exactly the payload's mapping. It is never changed."""
        wanted, defaults = self.payload["attribute_mapping"], self.payload["default_values"]

        def wrong(table: dict) -> list:
            found = []
            for column, (attribute, default) in table.items():
                if attribute.casefold() != wanted[column].casefold():
                    found.append(f"{column} is mapped to '{attribute}'" if attribute else f"{column} is not mapped")
                if default != defaults.get(column, ""):
                    found.append(f"{column} shows a different default value" if default else
                                 f"{column} shows no default value")
            return found

        deadline, table = monotonic() + self.timeout / 1000, None
        while monotonic() < deadline:
            table = self._read_mapping()
            if table and not wrong(table):
                break
            self.page.wait_for_timeout(POLL_MS)
        if not table:
            raise StageError("the mapping table does not list the expected CSV columns")
        problems = wrong(table)
        # Attribute names and which columns have a default; never the default values themselves.
        self.outcome.mapping = {"matched": not problems, "attributes": {c: a for c, (a, _) in table.items()},
                                "columns_with_default": [c for c, (_, d) in table.items() if d]}
        if problems:
            raise StageError("the attribute mapping differs from the payload: " + "; ".join(problems))

    def confirm(self) -> None:
        """After the accepted submit: read the IDs, leave the page and look the list up."""
        progress, page, ui, outcome = self.progress, self.page, self.ui, self.outcome
        with self._warn("confirm.ids"), progress.step("read the List ID and Upload Request ID", op="confirm.ids"):
            text = self._wait("confirmation_ids").inner_text()
            outcome.request_id_status, outcome.request_id = ui.labelled_id(text, "upload_request_id_text")
            status, list_id = ui.labelled_id(text, "list_id_text")
            if status != "not_found":               # the line may hold only the request ID
                outcome.observe_list_id("confirmation", [list_id] if list_id else [""])
        with self._warn("confirm.done"), progress.step("return to the lists page", op="confirm.done"):
            button = self._wait("done_button")
            with progress.action("click_done", "navigation"):
                button.click()
            self._wait_for_route("lists_page_route")
        with self._warn("lists.verify"), progress.step("find the new list", op="lists.verify"):
            self.lists.open()
            outcome.list_found_after = self.lists.check_name(self.name) == EXISTS
            if not outcome.list_found_after:
                raise StageError("the new list was not found by its name")
            outcome.observe_list_id("lists_page", self.lists.row_ids(self.name))
        if outcome.request_id is None:
            outcome.warnings.append(f"upload request ID: {outcome.request_id_status}")
        list_id, status = outcome.list_id()
        if status == "conflict":
            raise UncertainOutcome("the upload was accepted, but Netcore shows different list IDs for it")
        if list_id is None:
            outcome.warnings.append("list ID: not_found")

    def _wait_for_route(self, key: str) -> None:
        wanted = netcore.TENANT_ROOT + self.ui.route(key)
        self.page.wait_for_url(lambda url: url.split("?")[0].split("#")[0] == wanted,
                               timeout=netcore.NAVIGATION_TIMEOUT, wait_until="domcontentloaded")

    def _warn(self, op: str):
        return _Warn(self.outcome, op)


class _Warn:
    """After the accepted submit: a failed check becomes a warning, so it cannot look like a failed upload."""

    def __init__(self, outcome: Outcome, op: str) -> None:
        self.outcome, self.op = outcome, op

    def __enter__(self) -> None:
        pass

    def __exit__(self, kind, exc, _tb) -> bool:
        if exc is None or not isinstance(exc, STEP_ERRORS):
            return False
        detail = f": {exc}" if isinstance(exc, (StageError, ListsPageError, UiAmbiguous)) else f" ({kind.__name__})"
        self.outcome.warnings.append(f"{self.op} failed after the upload was accepted{detail}")
        return True
