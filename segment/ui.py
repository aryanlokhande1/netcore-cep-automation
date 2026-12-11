"""Netcore list/upload UI: one registry of every element the segment workflow touches.

Rule: no invented selectors. An entry is either
  - label   the exact visible wording from the operator's workflow description, matched by
            accessible name across a small set of roles (the role itself was not captured), or
  - role / css / route  taken from captured DOM evidence (the capture is named in `evidence`), or
  - None    evidence required: the run stops with UiEvidenceRequired before that step.
Every lookup must match exactly one visible element; zero or several stop the run.

Evidence sessions: docs/SEGMENT_MODULE.md, "UI evidence".
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

OPERATOR_WORDING = "operator workflow wording (2026-12-09); the capture keeps only its shape"
SESSION_A = "exploratory capture 20261210-053344"
SESSION_B = "exploratory capture 20261210-060804"
EVIDENCE_REQUIRED = "evidence required: capture with the exploratory browser"
# Roles a labelled choice may have when only its wording is known.
CHOICE_ROLES = ("radio", "tab", "option", "button", "checkbox", "menuitemradio", "link")


class UiEvidenceRequired(RuntimeError):
    """A selector has no evidence yet; nothing was dispatched for this step."""


class UiAmbiguous(RuntimeError):
    """A selector matched no element or several; nothing was dispatched for this step."""


@dataclass(frozen=True)
class Spec:
    kind: str                       # "label" | "role" | "css" | "route" | "pattern"
    value: str
    role: str | None = None         # for kind "role"
    roles: tuple = ()               # for kind "label"
    scope: str | None = None        # registry key of the containing element
    exact: bool = True


@dataclass(frozen=True)
class Element:
    key: str
    purpose: str
    spec: Spec | None
    evidence: str = EVIDENCE_REQUIRED


def label(text: str, roles=CHOICE_ROLES, scope: str | None = None) -> Spec:
    return Spec("label", text, roles=tuple(roles), scope=scope)


def css(selector: str, scope: str | None = None) -> Spec:
    return Spec("css", selector, scope=scope)


ELEMENTS = [
    # Lists page and reconciliation (pre-create check that the list name is unused).
    # Page states built from these entries: segment/lists.py.
    Element("lists_page_route", "lists page, relative to netcore.TENANT_ROOT", Spec("route", "/data/lists"),
            f"{SESSION_A}/002: navigated URL"),
    Element("lists_page_ready", "the lists page component", css("nxt-lists-listing"), f"{SESSION_A}/002-005"),
    Element("lists_title", "page title with the result count: Lists (N)", css(".nxt-listing-title", "lists_page_ready"),
            f"{SESSION_A}/002-004"),
    Element("lists_search_open", "icon that opens the search field",
            css('[data-sit="contact-lists-search-open"]', "lists_page_ready"), f"{SESSION_A}/002, 005"),
    Element("lists_search_input", "search field (hidden until opened)",
            css('input[data-sit="contact-lists-search"]', "lists_page_ready"), f"{SESSION_A}/003, 004"),
    Element("lists_search_close", "icon that closes the search field",
            css('[data-sit="contact-lists-search-close"]', "lists_page_ready"), f"{SESSION_A}/003, 004"),
    Element("lists_row_name", "list name of each result row; cut to 30 characters plus a bold '...' when longer",
            css("nxt-data-table tbody .nxt-list-split-title > span#name", "lists_page_ready"),
            f"{SESSION_A}/002 row 7, 003"),
    Element("lists_row_menu", "row menu button; its id is more_vert_<number>, the list ID",
            css('nxt-data-table tbody button[id^="more_vert_"]', "lists_page_ready"), f"{SESSION_A}/002, 003; {SESSION_B}/009 row 1"),
    Element("lists_empty", "panel shown when a search has no result",
            css("nxt-data-table .nxt-no-data", "lists_page_ready"), f"{SESSION_A}/004"),
    # Create list.
    # button#create_campaign is not unique (also the group button), so the name is used. Button names
    # are matched without case: the capture records rendered text, which CSS may have uppercased.
    Element("create_list_button", "button that opens the create-list form",
            Spec("role", "CREATE NEW", role="button", scope="lists_page_ready", exact=False), f"{SESSION_A}/002"),
    Element("create_list_form", "the create-list side panel", css("nxt-create-list"), f"{SESSION_A}/005"),
    Element("list_name_input", "list name field", css('input[data-sit="lname"]', "create_list_form"),
            f"{SESSION_A}/005"),
    Element("list_description_input", "list description field (optional payload value)",
            css('input[data-sit="description"]', "create_list_form"), f"{SESSION_A}/005"),
    Element("create_list_submit", "SAVE & ADD CONTACT; disabled while the name is empty (server write)",
            css("button#save_filter", "create_list_form"), f"{SESSION_A}/005"),
    Element("create_list_close", "X that closes the panel", css("a.nxt-close", "create_list_form"),
            f"{SESSION_A}/005"),
    # Add-contacts side panel, shown once the list is created.
    Element("add_contacts_form", "side panel: how to add contacts to the new list", css("nxt-add-contacts"),
            f"{SESSION_B}/002"),
    Element("identified_option", "Identified contact type (the default)",
            css('mat-radio-button[data-sit="add-contacts-radio-identified"]', "add_contacts_form"), f"{SESSION_B}/002"),
    Element("bulk_upload_option", "Bulk upload method (the default)",
            css('mat-radio-button[data-sit="add-contacts-radio-upload-bulk"]', "add_contacts_form"), f"{SESSION_B}/002"),
    Element("add_contacts_next", "NEXT: opens the upload page",
            css('button[data-sit="add-contacts-proceed"]', "add_contacts_form"), f"{SESSION_B}/002"),
    # Upload page, step 1: file.
    Element("upload_page_route", "upload page, relative to netcore.TENANT_ROOT; its query has list_id",
            Spec("route", "/data/all_contacts/upload_file"), f"{SESSION_B}/003: navigated URL"),
    Element("upload_form", "the Upload file step", css("nxt-upload-file"), f"{SESSION_B}/003-005"),
    Element("file_input", "the CSV file input; choosing a file uploads it at once (server write)",
            css('nxt-file-upload input[type="file"]', "upload_form"), f"{SESSION_B}/003 and network log"),
    Element("uploaded_file_ready", "name of the accepted file, beside Change file",
            css("span.nxt-semi-bold.word-break", "upload_form"), f"{SESSION_B}/004"),
    # Toggles have generated ids; each one follows its own heading in the document.
    Element("fix_typos_toggle", "Fix typos switch",
            css('xpath=.//h3[normalize-space(.)="Fix typos"]/following::button[@role="switch"][1]', "upload_form"),
            f"{SESSION_B}/004, 005"),
    Element("upload_selected_list", "one chip per list the upload goes into",
            css('mat-select#nxt-select_lists_dropdown mat-chip-option button[role="option"]', "upload_form"),
            f"{SESSION_B}/004, 005"),
    Element("next_step", "NEXT STEP in the page header: saves step 1, and on step 2 submits the upload (server writes)",
            css('button[data-sit="contact-next-step"]'), f"{SESSION_B}/003-007"),
    # Upload page, step 2: attribute mapping (filled in by Netcore; only read here).
    Element("mapping_tab_active", "Map attributes is the current step",
            css('a[data-sit="contact-header-tab-map-attributes"].active'), f"{SESSION_B}/006, 007"),
    Element("mapping_form", "the Map attributes step", css("nxt-map-attributes"), f"{SESSION_B}/006, 007"),
    Element("mapping_rows", "one row per CSV column; its last two cells show contact data and are never read",
            css("table tbody tr", "mapping_form"), f"{SESSION_B}/006, 007"),
    Element("mapping_column", "CSV column name, inside a mapping row", css("td:first-child"), f"{SESSION_B}/006"),
    Element("mapping_attribute", "mapped Netcore attribute (read-only field), inside a mapping row",
            css('ngn-attribute-dropdown[formcontrolname="mapped_attribute"] input'), f"{SESSION_B}/006"),
    Element("mapping_default", "default value field, inside a mapping row (only some rows have one)",
            css('input[formcontrolname="default_value"]'), f"{SESSION_B}/006"),
    # Upload page, step 3: confirmation.
    Element("status_tab_active", "Status is the current step",
            css('a[data-sit="contact-header-tab-status"].active'), f"{SESSION_B}/008"),
    Element("confirmation", "the Status step", css("nxt-status"), f"{SESSION_B}/008"),
    Element("confirmation_heading", "proof that Netcore accepted the upload request",
            css('h3:has-text("Upload request successful")', "confirmation"), f"{SESSION_B}/008"),
    Element("confirmation_ids", "the line with the Upload Request ID, under the heading",
            css(".nxt-card p.nxt-small", "confirmation"), f"{SESSION_B}/008"),
    Element("list_id_text", "List ID in the confirmation", Spec("pattern", "List ID"), OPERATOR_WORDING),
    Element("upload_request_id_text", "Upload Request ID in the confirmation", Spec("pattern", "Upload Request ID"),
            f"{SESSION_B}/008"),
    # Its id is "preview_publish", shared with the campaign header; data-sit is specific to contacts.
    Element("done_button", "DONE: returns to the lists page", css('button[data-sit="contact-done"]'),
            f"{SESSION_B}/008"),
]

ID_VALUE = re.compile(r"[A-Za-z0-9_-]{1,80}")


@dataclass
class Ui:
    elements: dict = field(default_factory=lambda: {e.key: e for e in ELEMENTS})

    def element(self, key: str) -> Element:
        return self.elements[key]

    def spec(self, key: str) -> Spec:
        spec = self.element(key).spec
        if spec is None:
            raise UiEvidenceRequired(f"UI evidence required for '{key}' ({self.element(key).purpose})")
        return spec

    def missing(self, keys=None) -> list:
        return [k for k in (keys or self.elements) if self.elements[k].spec is None]

    def route(self, key: str) -> str:
        spec = self.spec(key)
        if spec.kind != "route":
            raise UiEvidenceRequired(f"'{key}' is not a route")
        return spec.value

    def locator(self, page, key: str, within=None):
        """All matches (visible or not) of key, inside its registered scope or `within`."""
        spec = self.spec(key)
        root = within if within is not None else (self.one(page, spec.scope) if spec.scope else page)
        if spec.kind == "label":
            found = None
            for role in spec.roles:
                part = root.get_by_role(role, name=spec.value, exact=spec.exact)
                found = part if found is None else found.or_(part)
            return found
        if spec.kind == "role":
            return root.get_by_role(spec.role, name=spec.value or None, exact=spec.exact)
        if spec.kind == "css":
            return root.locator(spec.value)
        raise UiEvidenceRequired(f"'{key}' is not an element locator ({spec.kind})")

    def one(self, page, key: str, within=None):
        """Exactly one visible match, else UiAmbiguous (with the count only)."""
        matches = self.locator(page, key, within).filter(visible=True)
        count = matches.count()
        if count != 1:
            raise UiAmbiguous(f"'{key}' matched {count} visible elements, expected exactly 1")
        return matches

    def only(self, page, key: str, within=None):
        """Exactly one match whether visible or not (for hidden inputs), else UiAmbiguous."""
        matches = self.locator(page, key, within)
        count = matches.count()
        if count != 1:
            raise UiAmbiguous(f"'{key}' matched {count} elements, expected exactly 1")
        return matches

    def wait_one(self, page, key: str, timeout: int):
        """one(), after waiting up to timeout ms for a visible match. Raises Playwright's TimeoutError."""
        scope = self.spec(key).scope
        if scope:
            self.wait_one(page, scope, timeout)
        self.locator(page, key).filter(visible=True).first.wait_for(state="visible", timeout=timeout)
        return self.one(page, key)

    def all_visible(self, page, key: str, within=None) -> list:
        return self.locator(page, key, within).filter(visible=True).all()

    def labelled_id(self, text: str, key: str) -> tuple[str, str | None]:
        """(status, id) for "<label> <id>" in text: observed | not_found | ambiguous | invalid."""
        spec = self.spec(key)
        pattern = re.compile(r"\b" + re.escape(spec.value) + r"\b[\s:#(\-]*([^\s,;|]+)", re.IGNORECASE)
        values = list(dict.fromkeys(m.group(1).rstrip(".):") for m in pattern.finditer(text)))
        if not values:
            return "not_found", None
        if len(values) > 1:
            return "ambiguous", None
        # An ID has a digit: this refuses ordinary words ("Upload Request ID is ...").
        valid = ID_VALUE.fullmatch(values[0]) and any(ch.isdigit() for ch in values[0])
        return ("observed", values[0]) if valid else ("invalid", None)
