"""Focused regressions for the sealed two-candidate Schedule failure."""
import copy
import json
from types import SimpleNamespace

from modules.rcs import observer as observation
from modules.rcs.calendar import Calendar
from modules.rcs.contract import PAYLOAD_FILE
from test_rcs_ttl import local_browser, sample, TTL, observer


async def test_ttl_candidates_use_configuration_ownership(local_browser):
    browser = local_browser
    ttl = TTL.replace('Specify expiry', 'Specific date and time')
    # Summary's label can be nested below its heading in a separate semantic container.
    summary = '<div><h3>Summary</h3><div role="region"><span>Time to live</span><span>Dec 30, 2026 4:00 PM</span></div></div>'
    facts = await sample(browser, summary + ttl)
    assert facts['ttl_state']['status'] == 'BOUND'
    candidates = facts['ttl_state']['diagnostics']['candidates']
    assert len(candidates) == 2
    assert any(item['status'] != 'BOUND' for item in candidates)
    # Two nested TTL headings refer to the identical selected radio and expiry input.
    nested = '<section id="outer"><h3>TTL</h3>' + ttl + '</section>'
    facts = await sample(browser, nested)
    assert facts['ttl_state']['status'] == 'BOUND'
    assert facts['ttl_state']['section'] == '#expiry-section'
    assert facts['ttl_state']['diagnostics']['configuration_count'] == 1
    # Distinct controls remain ambiguous even when their values agree.
    other = ttl.replace('expiry-section', 'other-section').replace('"expiry"', '"other-expiry"')
    facts = await sample(browser, other + ttl)
    assert facts['ttl_state']['status'] == 'SECTION_AMBIGUOUS'
    assert facts['ttl_state']['diagnostics']['configuration_count'] == 2
    wrong_mode = ttl.replace('Specific date and time', 'Relative duration')
    assert (await sample(browser, wrong_mode))['ttl_state']['status'] == 'MODE_UNVERIFIED'


def test_schedule_minimum_five_seconds_and_readiness(monkeypatch):
    obj = observer()
    obj.schedule_document = obj.schedule_signature = obj.schedule_unchanged_since = None
    facts = {'visible_stage':True, 'schedule_loading':False,
             'fields':{'send_later':{'target':'#label','control':'#radio','selected':True,
                                    'rect':{'x':0,'y':0,'width':80,'height':20}}}}
    clock = [0.0]
    monkeypatch.setattr(observation, 'monotonic', lambda:clock[0])
    assert not obj.schedule_readiness(facts, ('owned',))['ready']
    clock[0] = 4.99
    assert not obj.schedule_readiness(facts, ('owned',))['ready']
    clock[0] = 5.0
    assert obj.schedule_readiness(facts, ('owned',))['ready']
    facts['schedule_loading'] = True
    assert not obj.schedule_readiness(facts, ('owned',))['ready']
    facts['schedule_loading'] = False
    clock[0] = 5.1
    assert not obj.schedule_readiness(facts, ('owned',))['ready']
    clock[0] = 5.4
    assert obj.schedule_readiness(facts, ('owned',))['ready']


async def test_existing_calendar_payload_to_december_apply(local_browser):
    from browser.observed_control import protected_document
    from browser.protected_tabs import bind_confirmed_primary_tab

    browser = local_browser
    script = r'''(()=>{
      location.hash='schedule';
      document.body.innerHTML=`<div aria-current="step">Schedule</div><main>
      <section><h3>When to send</h3><label><input type="radio" checked>Send later</label>
      <div><label for="send-date">Select date and time</label><input id="send-date" readonly value="Nov 30, 2026 3:45 PM"></div>
      <div><label for="zone">Timezone</label><select id="zone"><option>Asia/Kolkata</option></select></div></section>
      <section><h3>Time to live</h3><label><input type="radio" checked>Specific date and time</label>
      <label for="ttl-date">Expiry date and time</label><input id="ttl-date" readonly value="Dec 30, 2026 4:00 PM"></section>
      <aside id="summary">When to send: Nov 30, 2026 3:45 PM; Time zone: Asia/Kolkata</aside>
      <div id="picker" class="md-drppicker" style="display:none">
      <select id="month"></select><select id="year"><option>2026</option><option>2027</option></select>
      <table><thead><tr><td>Su</td><td>Mo</td><td>Tu</td><td>We</td><td>Th</td><td>Fr</td><td>Sa</td></tr></thead><tbody id="days"></tbody></table>
      <label for="hour">Hour</label><select id="hour"></select><label for="minute">Minute</label><select id="minute"></select>
      <button id="discard">DISCARD</button><button id="apply">APPLY</button></div></main>`;
      const get=id=>document.getElementById(id), names=['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
      names.forEach((n,i)=>get('month').add(new Option(n,String(i+1))));get('month').value='11';
      for(let i=0;i<24;i++)get('hour').add(new Option(String(i).padStart(2,'0'),String(i)));
      for(let i=0;i<60;i++)get('minute').add(new Option(String(i).padStart(2,'0'),String(i)));
      get('hour').value='15';get('minute').value='45';let selected=30;window.calendarActions=[];
      const draw=()=>{get('days').innerHTML='<tr>'+Array.from({length:31},(_,i)=>'<td class="'+(i+1===selected?'active':'')+'">'+(i+1)+'</td>').join('')+'</tr>';
        get('days').querySelectorAll('td').forEach(td=>td.onclick=()=>{selected=Number(td.textContent);window.calendarActions.push('day:'+selected);draw()});};draw();
      get('send-date').onclick=()=>{get('picker').style.display='block';window.calendarActions.push('open')};
      get('month').onchange=()=>{selected=null;window.calendarActions.push('month:'+get('month').value);draw()};
      get('apply').onclick=()=>{const value=names[Number(get('month').value)-1]+' '+selected+', '+get('year').value+' '+get('hour').value.padStart(2,'0')+':'+get('minute').value.padStart(2,'0');
        get('send-date').value=value;get('summary').innerText='When to send: '+value+'; Time zone: Asia/Kolkata';get('picker').style.display='none';window.calendarActions.push('apply');};
    })()'''
    await browser.page.evaluate(script)
    browser.setup_binding = bind_confirmed_primary_tab(browser)
    payload = json.loads(PAYLOAD_FILE.read_bytes())
    events = []
    async def protect(): return protected_document(browser)
    async def guard(document): assert document == await protect()
    executor = SimpleNamespace(browser=browser,payload=payload,protect=protect,guard_writes=guard,
        claim=lambda:None,count_action=lambda:None,event=lambda action,**kwargs:events.append(action),pending=False)
    calendar = Calendar(executor)
    result = await calendar.apply()
    when = payload['schedule']  # payload-driven fixture: the canonical approved schedule
    assert result == {'date': when['date'], 'time': when['time'], 'timezone': 'Asia/Kolkata',
                      'timezone_basis': 'SCHEDULE_DISPLAY'}
    assert await browser.page.evaluate('window.calendarActions') == [
        'open', 'month:12', 'day:' + str(int(when['date'][-2:])), 'apply']
    assert await browser.page.evaluate('document.getElementById("ttl-date").value') == 'Dec 30, 2026 4:00 PM'
    assert executor.pending is False
    # The same implementation derives all components from a different payload, too.
    alternate = copy.deepcopy(payload)
    alternate['schedule'].update(date='2027-02-03',time='09:17')
    executor.payload = alternate
    dynamic = Calendar(executor)
    assert (dynamic.expected.year,dynamic.expected.month,dynamic.settings['day'],dynamic.settings['hour'],dynamic.settings['minute']) == (2027,2,3,9,17)
