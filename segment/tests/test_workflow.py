"""The whole segment run against a fake tenant shaped like the captured pages.

Playwright serves every page and request itself: no network, synthetic contacts and credentials.
Fixture pages follow captures 20261210-053344 and 20261210-060804, so the real selectors are tested,
but only against our copy of the markup.
"""
import contextlib
import io
import json
import os
import signal
import sys
import tempfile
import types
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from segment.ui import Ui  # noqa: E402

try:
    from playwright.sync_api import sync_playwright
    from segment import run_result, run_segment
    from segment.workflow import Outcome
    netcore = run_segment.netcore
except ImportError:
    sync_playwright = None

NAME, LIST_ID, REQUEST_ID = "Segment test 1", "12355", "90210"
CONTACTS = ("zz.person@example.com", "9000000001", "Zedname")
CSV = f"CUSTID,EMAIL,MOBILE,FIRSTNAME\nT-1001,{CONTACTS[0]},{CONTACTS[1]},{CONTACTS[2]}\n"
MAPPING = {"CUSTID": "Customer ID", "EMAIL": "EMAIL", "MOBILE": "MOBILE", "FIRSTNAME": "FIRST_NAME"}
PAYLOAD = {"operation": "create_list_bulk_upload", "list_name": NAME, "audience_type": "identified",
           "upload_method": "bulk_upload", "fix_typos": True, "columns": list(MAPPING),
           "attribute_mapping": MAPPING, "default_values": {"FIRSTNAME": "Customer"}}
SETTINGS = types.SimpleNamespace(login_url="https://login.test/", account_name="fake-account",
                                 username="fake.user", password="fake-Pass-99", chromium_path=None)
WRITES = ("create_list", "upload_contacts", "save_contacts_attributes", "save_attribute_map")

STYLE = "<style>nxt-lists-listing,nxt-create-list,nxt-add-contacts,nxt-upload-file,nxt-map-attributes,nxt-status" \
        "{display:block} [hidden]{display:none!important}</style>"
LOGIN = """<form id="loginForm" onsubmit="event.preventDefault(); location='%s/home'">
<input id="accountName"><input id="userName"><input id="password" type="password">
<button id="btnLogin" type="submit">Login</button></form>"""
HOME = """<div class="nxt-ia-header-sticky"><button>CREATE</button></div>
<nxt-list><span class="nxt-listing-title">Campaigns</span></nxt-list>"""
LISTS = STYLE + """<nxt-lists-listing><div class="nxt-listing-title">Lists</div>
<span data-sit="contact-lists-search-open" onclick="s.hidden=false">open</span>
<input id="s" data-sit="contact-lists-search" hidden onkeydown="if(event.key==='Enter')load(this.value)">
<button id="create_campaign" onclick="f.hidden=false">Create new</button>
<nxt-data-table><table><tbody></tbody></table><div class="nxt-no-data" hidden>No results</div></nxt-data-table>
</nxt-lists-listing>
<nxt-create-list id="f" hidden><a class="nxt-close">x</a><input data-sit="lname" oninput="save_filter.disabled=!this.value">
<input data-sit="description"><button id="save_filter" disabled onclick="create()">SAVE &amp; ADD CONTACT</button></nxt-create-list>
<nxt-add-contacts id="a" hidden>
<mat-radio-button data-sit="add-contacts-radio-identified"><input type="radio" name="t" id="t1"><label for="t1">Identified</label></mat-radio-button>
<mat-radio-button data-sit="add-contacts-radio-anonymous"><input type="radio" name="t" id="t2" checked><label for="t2">Anonymous</label></mat-radio-button>
<mat-radio-button data-sit="add-contacts-radio-upload-bulk"><input type="radio" name="m" id="m1" checked><label for="m1">Bulk upload</label></mat-radio-button>
<button data-sit="add-contacts-proceed" onclick="location='@ROOT@/data/all_contacts/upload_file?add=1&list_id=@ID@&list_name=x'">NEXT</button>
</nxt-add-contacts>
<script>
const post = (p, b) => fetch(p, {method: 'POST', body: b});
async function load(q) {
  const d = await (await post('/alldata/lists/get_list', q)).json();
  document.querySelector('.nxt-listing-title').textContent = `Lists (${d.total})`;
  document.querySelector('tbody').innerHTML = d.rows.map(([n, i]) => `<tr><td><div class="nxt-list-split-title">
    <span id="name">${n}</span></div><button id="more_vert_${i}">m</button></td></tr>`).join('');
  document.querySelector('.nxt-no-data').hidden = !!d.total;
}
async function create() {
  const r = await post('/alldata/lists/create_list', document.querySelector('[data-sit=lname]').value);
  if (r.ok) { f.hidden = true; a.hidden = false; }
}
load('');
</script>"""
UPLOAD = STYLE + """<a data-sit="contact-header-tab-upload-file" class="active">1</a>
<a id="tm" data-sit="contact-header-tab-map-attributes">2</a><a id="ts" data-sit="contact-header-tab-status">3</a>
<button id="next_step" data-sit="contact-next-step" disabled onclick="next()">NEXT STEP</button>
<button id="preview_publish" data-sit="contact-done" hidden onclick="location='@ROOT@/data/lists'">DONE</button>
<nxt-upload-file id="s1"><nxt-file-upload><input type="file" onchange="send(this)" style="opacity:0"></nxt-file-upload>
<div id="after" hidden><span class="nxt-semi-bold word-break" id="fn"></span>
<h3><strong>Fix typos</strong></h3><button role="switch" aria-checked="false"
 onclick="this.setAttribute('aria-checked', this.getAttribute('aria-checked') !== 'true')">t</button>
<h3><strong>Add to list</strong></h3><button role="switch" aria-checked="true">t</button>
<mat-select id="nxt-select_lists_dropdown"><mat-chip-option><button role="option">@CHIP@</button></mat-chip-option></mat-select>
</div></nxt-upload-file>
<nxt-map-attributes id="s2" hidden><table><thead><tr><th>CSV headers</th></tr></thead><tbody>@ROWS@</tbody></table></nxt-map-attributes>
<nxt-status id="s3" hidden><div class="nxt-card"><h3>Upload request successful</h3>
<p class="nxt-small">@CONFIRMATION@</p></div></nxt-status>
<script>
const post = p => fetch('/v1/contacts/' + p, {method: 'POST', body: 'x'});
async function send(i) {
  const name = i.files[0].name;
  if (!(await post('upload_contacts')).ok) return;
  fn.textContent = name; after.hidden = false; next_step.disabled = false;
}
let step = 1;
async function next() {
  if (!(await post(step === 1 ? 'save_contacts_attributes' : 'save_attribute_map')).ok) return;
  if (step++ === 1) { s1.hidden = true; s2.hidden = false; tm.className = 'active'; }
  else { s2.hidden = true; s3.hidden = false; tm.className = ''; ts.className = 'active';
         next_step.hidden = true; preview_publish.hidden = false; }
}
</script>"""


class PureTests(unittest.TestCase):
    def test_every_element_has_a_selector(self):
        self.assertEqual(Ui().missing(), [])
        for element in Ui().elements.values():
            if element.spec.scope:
                self.assertIn(element.spec.scope, Ui().elements, element.key)

    def test_labelled_ids(self):
        ui = Ui()
        for text, expected in (("Upload request ID: 90210", ("observed", "90210")),
                               ("Upload Request ID : ab-12 | List ID: 7", ("observed", "ab-12")),
                               ("Upload request ID (90210).", ("observed", "90210")),
                               ("Upload request ID is pending", ("invalid", None)),
                               ("Upload request ID 1, Upload request ID 2", ("ambiguous", None)),
                               ("Nothing", ("not_found", None))):
            self.assertEqual(ui.labelled_id(text, "upload_request_id_text"), expected, text)


@unittest.skipIf(sync_playwright is None, "Playwright is not installed")
class ResultTests(unittest.TestCase):
    def test_list_id_needs_agreeing_sources(self):
        outcome = Outcome()
        self.assertEqual(outcome.list_id(), (None, "not_found"))
        outcome.observe_list_id("a", ["7"])
        self.assertEqual(outcome.list_id(), ("7", "observed"))
        outcome.observe_list_id("b", ["not-a-number"])
        self.assertEqual(outcome.list_id(), ("7", "observed"))
        outcome.observe_list_id("b", ["7"])
        self.assertEqual(outcome.list_id(), ("7", "verified"))
        outcome.observe_list_id("c", ["8"])
        self.assertEqual(outcome.list_id(), (None, "conflict"))

    def test_states_follow_the_server_writes(self):
        def write(op, verified):
            return {"op": op, "persistence": "server", "dispatch": "dispatched", "verified": verified}
        create, send = write("create.submit", True), write("upload.file", True)
        for actions, expected in (([], ("none", "none")),
                                  ([write("create.submit", False)], ("possible", "none")),
                                  ([create], ("created", "none")),
                                  ([create, write("upload.file", False)], ("created", "file_sent")),
                                  ([create, send, write("submit.click", None)], ("created", "possible")),
                                  ([create, send, write("submit.click", True)], ("created", "submitted"))):
            self.assertEqual((run_result.list_state(actions), run_result.upload_state(actions)), expected)

    def test_complete_needs_confirmation(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
            run_segment.main(["--payload", "x.json", "--stop-after", "complete"])
        self.assertEqual(caught.exception.code, 2)

    def test_invalid_payload_writes_a_result(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stderr(io.StringIO()):
            path, result = Path(tmp) / "p.json", Path(tmp) / "r.json"
            path.write_text(json.dumps({**PAYLOAD, "default_values": {"FIRSTNAME": "<fill in>"}}))
            code = run_segment.main(["--payload", str(path), "--validate-only", "--result-file", str(result)])
            document = json.loads(result.read_text())
        self.assertEqual((code, document["status"], document["list"]["state"]), (2, "invalid_input", "none"))
        self.assertIn("placeholder", document["failure"]["reason"])


@unittest.skipIf(sync_playwright is None, "Playwright is not installed")
class RunTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        cls.addClassCleanup(cls.playwright.stop)
        cls.browser = cls.playwright.chromium.launch(headless=True)
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.lists = {f"Other {i}": str(100 + i) for i in range(12)}
        self.calls, self.fail, self.ignore = Counter(), set(), set()
        self.mapping, self.default, self.chip = dict(MAPPING), "Customer", NAME
        self.confirmation = f"Upload request ID: {REQUEST_ID} | List ID: {LIST_ID}"
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.temporary = None
        for target, name, value in ((netcore, "UI_TIMEOUT", 3_000), (netcore, "NAVIGATION_TIMEOUT", 5_000),
                                    (run_segment, "browser_context", self.context),
                                    (run_segment.engine_run, "load_settings", lambda path: SETTINGS),
                                    (run_segment.s3_input, "load_settings", lambda path, require_uri:
                                     {"region": "ap-south-1", "uri": "s3://test-bucket/segment.csv"}),
                                    (run_segment.s3_input, "make_client", lambda region: None),
                                    (run_segment.s3_input, "downloaded", self.downloaded)):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    @contextlib.contextmanager
    def downloaded(self, location, client):
        with tempfile.TemporaryDirectory() as directory:
            path = self.temporary = Path(directory) / "segment.csv"
            path.write_text(CSV)
            yield types.SimpleNamespace(path=path, size=len(CSV), etag="abc", version_id=None, sha256="0" * 64)

    @contextlib.contextmanager
    def context(self, settings):
        context = self.browser.new_context()
        try:
            context.route("**/*", self.serve)
            yield context
        finally:
            context.close()

    def serve(self, route):
        request = route.request
        path = urlsplit(request.url).path
        if request.method == "POST":
            op = path.rsplit("/", 1)[1]
            self.calls[op] += 1
            if op in self.fail:
                return route.fulfill(status=500, json={})
            body = request.post_data or ""
            if op == "create_list":
                self.lists[body] = LIST_ID
            found = [[n, i] for n, i in self.lists.items() if body.lower() in n.lower()] if op == "get_list" else []
            return route.fulfill(json={"total": len(found), "rows": found[:10]})
        if request.url.startswith(SETTINGS.login_url):
            page = LOGIN % netcore.TENANT_ROOT
        elif path.endswith("/data/lists"):
            page = LISTS
        elif path.endswith("/upload_file"):
            # The last cells imitate Netcore's sample data: contact values that must stay out of evidence.
            rows = "".join(f"<tr><td>{column}</td><td><ngn-attribute-dropdown formcontrolname='mapped_attribute'>"
                           f"<input readonly value='{self.mapping[column]}'></ngn-attribute-dropdown></td><td>"
                           + (f"<input formcontrolname='default_value' value='{self.default}'>"
                              if column == "FIRSTNAME" else "") + f"</td><td>{CONTACTS[0]}</td></tr>" for column in MAPPING)
            page = UPLOAD.replace("@ROWS@", rows).replace("@CHIP@", self.chip).replace("@CONFIRMATION@", self.confirmation)
        else:
            page = HOME
        route.fulfill(content_type="text/html", body=page.replace("@ROOT@", netcore.TENANT_ROOT).replace("@ID@", LIST_ID))

    def run_segment(self, *extra, payload=PAYLOAD):
        path, result = self.tmp / "payload.json", self.tmp / "result.json"
        path.write_text(json.dumps(payload))
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = run_segment.main(["--payload", str(path), "--result-file", str(result),
                                     "--run-root", str(self.tmp / "runs"), *extra])
        self.output = out.getvalue()
        document = json.loads(result.read_text())
        self.assertEqual(document["exit_code"], code)
        self.assertTrue(document["input"]["temporary_copy_deleted"])
        self.assertFalse(self.temporary.exists())
        evidence = self.output + result.read_text() + "".join(p.read_text() for p in (self.tmp / "runs").rglob("*.json*"))
        for value in (*CONTACTS, "T-1001", SETTINGS.password, SETTINGS.username):
            self.assertNotIn(value, evidence)
        return code, document

    def complete(self, *extra):
        return self.run_segment("--stop-after", "complete", "--confirm-create", *extra)

    def writes(self):
        return [self.calls[op] for op in WRITES]

    def test_complete_run(self):
        code, document = self.complete()
        self.assertEqual((code, document["status"]), (0, "verified"), self.output)
        self.assertEqual(self.writes(), [1, 1, 1, 1])
        self.assertEqual({k: document["list"][k] for k in ("state", "id", "id_status", "found_after_upload")},
                         {"state": "created", "id": LIST_ID, "id_status": "verified", "found_after_upload": True})
        self.assertEqual(sorted(document["list"]["id_sources"]), ["confirmation", "lists_page", "upload_page_url"])
        self.assertEqual((document["upload"]["state"], document["upload"]["request_id"]), ("submitted", REQUEST_ID))
        self.assertTrue(document["upload"]["mapping"]["matched"])
        self.assertEqual((document["warnings"], document["failure"]), ([], None))

    def test_default_run_writes_nothing(self):
        code, document = self.run_segment()
        self.assertEqual((code, document["status"], document["list"]["existing_list_check"]),
                         (0, "stage_verified", "absent"), self.output)
        self.assertEqual(self.writes(), [0, 0, 0, 0])

    def test_existing_list_is_a_conflict(self):
        self.lists[NAME.upper()] = "55"
        code, document = self.complete()
        self.assertEqual((code, document["status"]), (4, "conflict"), self.output)
        self.assertEqual(self.writes(), [0, 0, 0, 0])

    def test_a_rejected_write_is_uncertain_and_never_repeated(self):
        states = (("possible", "none"), ("created", "file_sent"), ("created", "file_sent"), ("created", "possible"))
        for index, (op, expected) in enumerate(zip(WRITES, states)):
            with self.subTest(op):
                self.calls.clear()
                self.lists.pop(NAME, None)
                self.fail = {op}
                code, document = self.complete()
                self.assertEqual((code, document["status"]), (3, "uncertain"), self.output)
                self.assertEqual(self.writes(), [1] * (index + 1) + [0] * (3 - index))
                self.assertEqual((document["list"]["state"], document["upload"]["state"]), expected)
                self.assertEqual(document["failure"]["classification"], "outcome_uncertain")

    def test_wrong_mapping_stops_before_submit(self):
        self.mapping["MOBILE"] = "PHONE_2"
        code, document = self.complete("--capture-dom-on-failure")
        self.assertEqual(code, 1, self.output)
        self.assertEqual(self.writes(), [1, 1, 1, 0])
        self.assertIn("MOBILE is mapped to 'PHONE_2'", document["failure"]["reason"])
        self.assertEqual((document["list"]["state"], document["upload"]["state"]), ("created", "file_sent"))
        self.assertEqual(document["evidence"]["failure_dom"], "failure-dom.json", self.output)

    def test_unexpected_default_value_stops_before_submit_without_showing_it(self):
        self.default = "Unexpected"
        code, document = self.complete()
        self.assertEqual((code, self.calls["save_attribute_map"]), (1, 0), self.output)
        self.assertNotIn("Unexpected", json.dumps(document))

    def test_another_selected_list_stops_before_submit(self):
        self.chip = "Other 1"
        code, _ = self.complete()
        self.assertEqual((code, self.writes()), (1, [1, 1, 0, 0]), self.output)

    def test_unreadable_confirmation_is_a_warning(self):
        self.confirmation = "Thank you"
        code, document = self.complete()
        self.assertEqual((code, document["upload"]["state"]), (0, "submitted"), self.output)
        self.assertEqual(document["warnings"], ["upload request ID: not_found"])
        self.assertEqual((document["list"]["id"], document["list"]["id_status"]), (LIST_ID, "verified"))

    def test_different_list_ids_are_uncertain(self):
        self.confirmation = f"Upload request ID: {REQUEST_ID} | List ID: 999"
        code, document = self.complete()
        self.assertEqual((code, document["list"]["id"], document["list"]["id_status"]), (3, None, "conflict"), self.output)
        self.assertEqual(document["upload"]["state"], "submitted")

    def test_sigterm_removes_the_csv_and_writes_the_result(self):
        def stop(workflow):
            os.kill(os.getpid(), signal.SIGTERM)
        with mock.patch.object(run_segment.SegmentWorkflow, "check_name", stop):
            code, document = self.complete()
        self.assertEqual((code, document["status"], document["failure"]["interrupted_by"]),
                         (130, "interrupted", "SIGTERM"), self.output)
        self.assertEqual(self.writes(), [0, 0, 0, 0])


if __name__ == "__main__":
    unittest.main()
