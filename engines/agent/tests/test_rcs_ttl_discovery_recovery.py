"""Read-only TTL ownership regressions from the sealed Schedule blocker."""
import pytest
from test_rcs_ttl import local_browser, sample, observer, SCHEDULED


async def test_radio_wrapper_does_not_hide_sibling_expiry(local_browser):
    html = '<section id="ttl-owner"><div><h3>Time to live</h3><label><input type="radio" checked>Specific date and time</label></div><div><label for="expiry">Expiry date and time</label><input id="expiry" value="Dec 30, 2026 4:00 PM"></div></section>'
    facts = await sample(local_browser, html)
    assert facts["ttl_state"]["status"] == "BOUND"
    assert facts["ttl_state"]["section"] == "#ttl-owner"
    assert observer().ttl_check(facts, SCHEDULED)["status"] == "VERIFIED"


async def test_split_date_time_preserves_complete_default(local_browser):
    html = '<section><h3>Time to live</h3><div><label><input type="radio" checked>Specific date and time</label></div><label for="expiry-date">Expiry date</label><input type="date" id="expiry-date" value="2026-12-30"><label for="expiry-time">Expiry time</label><input type="time" id="expiry-time" value="16:45"></section>'
    facts = await sample(local_browser, html)
    assert facts["ttl_state"]["status"] == "BOUND"
    obj = observer()
    assert obj.ttl_check(facts, SCHEDULED, remember=True)["expiry"] == "2026-12-30T16:45:00"
    await local_browser.page.evaluate('document.getElementById("expiry-time").value="16:46"')
    from modules.rcs.surface import SURFACE
    import json
    current = await local_browser.page.evaluate(SURFACE.replace("SETTINGS", json.dumps({"stage":"schedule", "fields":{}, "values":{}, "picker":None})))
    assert obj.ttl_check(current, SCHEDULED)["status"] == "DEFAULT_CHANGED"


async def test_date_only_and_cross_send_controls_cannot_prove_expiry(local_browser):
    html = '<section><h3>Time to live</h3><div><label><input type="radio" checked>Specific date and time</label></div><input type="date" value="2026-12-30"></section>'
    facts = await sample(local_browser, html)
    assert observer().ttl_check(facts, SCHEDULED)["status"] != "VERIFIED"
    html = '<div><h3>Time to live</h3><div><label><input type="radio" checked>Specific date and time</label></div></div>'
    facts = await sample(local_browser, html)
    assert facts["ttl_state"]["status"] == "CONTROL_MISSING"


async def test_rejected_schedule_calls_retain_exact_failure_evidence():
    from types import SimpleNamespace
    from modules.rcs.tools import CampaignTools
    obj = object.__new__(CampaignTools)
    obj.observer = SimpleNamespace(stage="schedule")
    obj.stop = None
    obj.schedule_rejected_calls = 0
    obj.pending = False
    events = []
    obj.event = lambda action, **details: events.append({"action":action, **details})
    async def forbidden(**kwargs): raise AssertionError("browser invoked")
    for _ in range(2):
        result = await obj.invoke("observe_rcs", forbidden, {"approach":"visual", "focus":"ttl"})
    assert result["code"] == "RCS_SCHEDULE_REPEATED_REJECTED_CALL"
    assert len(events) == 2
    assert events[0]["code"] == "RCS_TTL_VISUAL_UNSUPPORTED"
    assert all(event["rejected_before_dispatch"] for event in events)
    assert events[1]["arguments"] == {"approach":"visual", "focus":"ttl"}


async def test_ttl_accessibility_focus_performs_real_semantic_read(local_browser):
    from types import SimpleNamespace
    from modules.rcs.tools import CampaignTools
    browser = local_browser
    initial = await sample(browser)
    obj = object.__new__(CampaignTools)
    obj.observer = SimpleNamespace(stage="schedule")
    obj.browser = browser
    obj.observations = {}
    obj.event = lambda *args, **kwargs: None
    # Use the fixture's real current CDP session, with no writes or model calls.
    document = ("fixture", browser.guard.primary_session)
    async def read(): return {"fields":{"ttl":True}}
    async def current_sample(): return initial, document
    async def protect(): return document
    obj.read = obj.recover_ttl = read
    obj.observer.sample = current_sample
    obj.protect = protect
    result = await obj.observe(approach="accessibility", focus="ttl")
    assert result["diagnostic_source"] == "owned_ttl_dom_with_accessibility"
    assert any(item["name"] == "Specific date and time" for item in result["accessibility"])


@pytest.mark.parametrize("route", ["schedule", "transition"])
async def test_autonomous_recovery_stops_before_operator_console(route, monkeypatch):
    from types import SimpleNamespace
    from modules.rcs.tools import CampaignTools
    from modules.rcs.schedule_recovery import ScheduleRecovery
    from modules.whatsapp.contract import V2Stop
    import browser.operator_console as console
    def forbidden(*args, **kwargs): raise AssertionError("OperatorConsole opened")
    monkeypatch.setattr(console, "OperatorConsole", forbidden)
    tools = object.__new__(CampaignTools)
    tools.autonomous_mode = True
    tools.pending = False
    events = []
    tools.event = lambda action, **details: events.append((action, details))
    with pytest.raises(V2Stop, match="RCS_AUTONOMOUS_RECOVERY_EXHAUSTED"):
        if route == "schedule":
            recovery = ScheduleRecovery(tools)
            recovery.approaches = ["dom", "accessibility"]
            await recovery.handoff()
        else:
            await tools.handoff_obstruction(None, {})
    assert events[0][1]["dispatch_status"] == "NOT_DISPATCHED"
    assert events[0][1]["operator_assistance_permitted"] is False


async def test_expired_launch_grant_stops_before_protected_browser_read():
    from modules.rcs.tools import CampaignTools
    from modules.whatsapp.contract import V2Stop
    from types import SimpleNamespace
    tools = object.__new__(CampaignTools)
    def expired(): raise V2Stop("RCS_LAUNCH_GRANT_EXPIRED", owner="authorization", unsafe=True)
    async def forbidden(**kwargs): raise AssertionError("browser read after expired grant")
    tools.launch_grant = SimpleNamespace(require_unexpired=expired)
    tools.observer = SimpleNamespace(protect=forbidden)
    with pytest.raises(V2Stop, match="RCS_LAUNCH_GRANT_EXPIRED"):
        await tools.protect()


@pytest.mark.parametrize("attempted,expected", [([], "dom"), (["dom"], "accessibility"), (["dom", "accessibility"], None)])
def test_unresolved_ttl_recommends_distinct_read_only_discovery(attempted, expected):
    from types import SimpleNamespace
    from modules.rcs.tools import CampaignTools
    tools = object.__new__(CampaignTools)
    tools.observer = SimpleNamespace(stage="schedule", last={"stage":"schedule", "visible":True, "fields":{"send_later":True,"schedule":False,"ttl":False}})
    tools.picker_observations = {}
    tools.last_tool_failure = {"stage":"schedule", "field":"schedule", "code":"RCS_TTL_CONTROL_MISSING"}
    tools.pending = False
    tools.stop = None
    tools.transition_obstruction = None
    tools.events = [{"stage":"schedule", "action":"observe_rcs", "arguments":{"approach":mode,"focus":"ttl"}} for mode in attempted]
    recommendation = tools.execution_state()["next"]
    assert recommendation == ({"tool":"observe_rcs", "arguments":{"approach":expected,"focus":"ttl"}} if expected else None)


async def test_semantic_expiry_display_is_diagnostic_not_assumed_input(local_browser):
    html = '<section><div><h3>Time to live</h3><label><input type="radio" checked>Specific date and time</label></div><output>Dec 30, 2026 4:00 PM</output><p>Expires 30 days after delivery</p></section>'
    facts = await sample(local_browser, html)
    state = facts["ttl_state"]
    assert state["status"] == "CONTROL_MISSING"
    assert state["diagnostics"]["display_candidates"][0]["displayed_value"] == "Dec 30, 2026 4:00 PM"
    assert observer().ttl_check(facts, SCHEDULED)["status"] != "VERIFIED"


@pytest.mark.parametrize("verified", [False, True])
async def test_cached_ttl_miss_requires_new_independent_full_expiry(verified):
    from types import SimpleNamespace
    from modules.rcs.tools import CampaignTools
    obj = object.__new__(CampaignTools)
    obj.observer = SimpleNamespace(stage="schedule", original_ttl=object() if verified else None)
    obj.control_revision = 0
    obj.schedule_rejected_calls = 0
    obj.stop = None
    obj.pending = False
    args = {"field":"schedule"}
    signature = ("schedule", 0, "set_rcs_field", tuple(sorted(args.items())))
    obj.failures = {signature:"RCS_TTL_CONTROL_MISSING"}
    obj.event = lambda *args, **kwargs: None
    async def read(): return {"fields":{"ttl":verified}}
    obj.read = read
    called = []
    async def handler(**kwargs):
        called.append(kwargs)
        return {"ok":True}
    result = await obj.invoke("set_rcs_field", handler, args)
    assert result["ok"] is verified
    assert bool(called) is verified
    assert (signature in obj.failures) is not verified
