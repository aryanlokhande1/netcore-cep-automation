"""Bounded operator recovery on the owned SMS campaign tab."""

import asyncio
import calendar
import json
from time import monotonic

from browser.observed_control import observed_node
from browser.protected_tabs import TabProtectionError
from modules.sms.executor import SURFACE, unresolved_prerequisites
from modules.sms.picker_preparation import GALLERY_CONTROLS
from modules.sms.preflight import verify_future_schedule
from modules.whatsapp.contract import V2Stop


HANDOFF_GUARD = r"""((s,readSchedule,readCalendar) => {
  const root=document.querySelector(s.scope), url=location.href;
  if(!root || window.__netcoreSMSHandoff)return false;
  const state={changed:false,applied:false,denied:0,inputBlocked:0,allowed:{},rejected:{},menu:null};
  const count=(counts,kind)=>{counts[kind]=(counts[kind]||0)+1;};
  const controller=new AbortController();
  const listen=(name,fn)=>window.addEventListener(name,fn,{capture:true,signal:controller.signal});
  const live=()=>root.isConnected&&location.href===url;
  const block=e=>{e.preventDefault();e.stopImmediatePropagation();};
  const visible=n=>!!n?.getClientRects().length&&getComputedStyle(n).visibility==='visible'&&
    !n.closest('[aria-hidden=true],[inert],[aria-disabled=true],[disabled],iframe');
  const norm=t=>String(t??'').replace(/\s+/g,' ').trim();
  const direct=n=>norm([...n.childNodes].filter(x=>x.nodeType===3).map(x=>x.textContent).join(' '));
  const label=n=>norm(n?.getAttribute('aria-label')||n?.getAttribute('title')||n?.innerText||n?.value);
  const protectedLabel=/\b(?:publish|activate|send now|send campaign|save|finish later|create|edit|duplicate|delete|remove|next step|preview)\b|^send$/i;
  const control='button,a,input,select,textarea,label,[role=button],[role=radio],[role=combobox],[role=option],[role=menuitem],[role=gridcell],[contenteditable],[onclick]';
  const safe=n=>visible(n)&&!n.matches(':disabled')&&
    (!n.matches('[readonly]')||s.stage==='schedule'&&
      readCalendar()?.date?.selector&&document.querySelector(readCalendar().date.selector)===n)&&
    !n.closest('[data-create],[formaction],a[target],a[download],a[ping]')&&
    !(n.form&&n.type==='submit')&&(!n.closest('a[href]')||
      ['','#','javascript:void(0)','javascript:void(0);'].includes(n.closest('a[href]').getAttribute('href').trim()))&&
    ![label(n),n.getAttribute('aria-label'),n.getAttribute('title'),norm(n.innerText)].some(x=>protectedLabel.test(x));
""" + GALLERY_CONTROLS + r"""
  const inGallery=n=>{
    const heading=galleryHeading(root);
    return !!heading&&root.contains(n)&&!n.contains(heading)&&
      Boolean(heading.compareDocumentPosition(n)&Node.DOCUMENT_POSITION_FOLLOWING);
  };
  const toolbar=n=>{
    const category=galleryCategory(root);
    if(!category||!inGallery(n)||n.contains(category)||category.contains(n))return false;
    const a=n.getBoundingClientRect(),b=category.getBoundingClientRect();
    return Math.abs((a.top+a.bottom-b.top-b.bottom)/2)<=Math.max(a.height,b.height)/2 &&
      a.right<=b.left+2&&b.left-a.right<=96;
  };
  const search=n=>safe(n)&&n.matches('input[type=search],input[type=text],input:not([type])')&&
    !['username','current-password','new-password','one-time-code'].includes(n.autocomplete)&&
    (toolbar(n)||inGallery(n)&&(n.type==='search'||galleryToolbarSearch(root,n)));
  const iconCandidate=n=>safe(n)&&toolbar(n)&&/^(?:search)?$/i.test(label(n))&&n.getBoundingClientRect().width<=72;
  const iconSearch=n=>n.matches('button,[role=button]')&&toolbar(n)&&
    (gallerySearchToggle(root)===n||iconCandidate(n)&&
      [...root.querySelectorAll('button,[role=button]')].filter(iconCandidate).length===1);
  const menuTrigger=n=>n.matches('button,[role=button]')&&inGallery(n)&&
    ((n.matches('.mat-mdc-menu-trigger.nxt-menu-btn')&&n.closest('.nxt-hover-action-btn'))||
      galleryCardMenu(root,n));
  const approvedCard=trigger=>{
    for(let n=trigger.parentElement;n&&n!==root&&inGallery(n);n=n.parentElement){
      const values=[...n.querySelectorAll('*')].filter(visible);
      const id=t=>/^ID:\s*(\d+)(?:\s*\|?\s*DLT ID:\s*\S+)?$/i.exec(t)?.[1];
      const ids=values.filter(el=>!Array.from(el.children).some(child=>id(norm(child.innerText))))
        .map(el=>id(direct(el))||id(norm(el.innerText))).filter(Boolean);
      if(ids.length>1)return false;
      if(ids.length===1&&ids[0]===s.id&&values.some(el=>direct(el)===s.name||el.getAttribute('title')===s.name))
        return true;
    }
    return false;
  };
  const menus=()=>[...document.querySelectorAll('[role=menu]')].filter(visible);
  const approvedUse=n=>{
    const opened=state.menu;
    if(state.applied||!opened?.approved||!opened.trigger.isConnected||
      !approvedCard(opened.trigger)||!/^use$/i.test(label(n)))return false;
    const menu=n.closest('[role=menu]');
    if(!menu)return false;
    const ids=['aria-controls','aria-owns'].flatMap(k=>(opened.trigger.getAttribute(k)||'').split(/\s+/));
    if(menu.id&&ids.includes(menu.id))return true;
    const a=opened.trigger.getBoundingClientRect(),b=menu.getBoundingClientRect();
    const nearby=b.left<=a.right+60&&b.right>=a.left-60&&b.top<=a.bottom+60&&b.bottom>=a.top-60;
    return nearby&&opened.trigger.getAttribute('aria-expanded')==='true'&&!opened.prior.includes(menu)&&
      menus().filter(m=>!opened.prior.includes(m)).length===1;
  };
  const nodeAt=(selector,n)=>!!selector&&document.querySelector(selector)?.contains(n);
  const scheduleAction=n=>{
    if(state.applied)return null;
    const facts=readSchedule(), f=facts.fields, sched=f?.schedule_datetime;
    if(!facts.stage_visible||!sched)return null;
    const calendar=readCalendar(), w=calendar?.widget;
    if(root.contains(n)&&(nodeAt(f.send_type?.selector,n)||nodeAt(calendar?.send_later_label?.selector,n)||
        n.matches('label')&&/^send later$/i.test(label(n))&&n.control?.type==='radio'))return 'mode';
    if(root.contains(n)&&(nodeAt(sched.date?.selector,n)||nodeAt(sched.time?.selector,n)))
      return 'schedule_input';
    if(root.contains(n)&&nodeAt(calendar?.date?.selector,n))return 'calendar_open';
    const dateOK=w&&w.year===s.year&&s.months.includes(w.month)&&w.day_selected&&
      Number(w.hour_value)===s.hour&&Number(w.minute_value)===s.minute;
    if((root.contains(n)&&nodeAt(sched.apply?.selector,n)&&sched.date_matches&&sched.time_matches&&sched.zone_matches&&f.send_type?.matched||
        nodeAt(w?.apply?.selector,n)&&dateOK&&calendar.send_later&&calendar.timezone.length===1&&
        s.zones.includes(calendar.timezone[0]))&&Date.now()<s.deadline)return 'apply';
    if(w&&((w.year===s.year&&s.months.includes(w.month)&&nodeAt(w.day?.selector,n))||
      ['next','previous','hour','minute','hour_option','minute_option'].some(k=>nodeAt(w[k]?.selector,n))))
      return 'calendar';
    return null;
  };
  const audienceAction=n=>{
    const facts=readSchedule(), fields=facts.fields, picker=fields?.include_audience;
    if(!facts.stage_visible||!fields?.audience_type?.matched||!picker?.matched)return null;
    const popup=picker.popup&&document.querySelector(picker.popup);
    if(!popup)return null;
    const pane=popup.closest('.cdk-overlay-pane');
    const wrapper=pane?.parentElement?.classList.contains('cdk-overlay-connected-position-bounding-box')?
      pane.parentElement:pane;
    if(n===wrapper?.previousElementSibling&&n.classList.contains('cdk-overlay-backdrop'))return 'dismiss';
    if(nodeAt(picker.selector,n)||nodeAt(picker.search?.selector,n))return 'dismiss';
    return null;
  };
  const action=n=>{
    if(state.closed||!live()||!n||!safe(n))return null;
    if(s.stage==='audience')return audienceAction(n);
    if(s.stage==='schedule')return scheduleAction(n);
    if(approvedUse(n))return 'use';
    if(search(n)||iconSearch(n))return 'search';
    if(menuTrigger(n))return 'menu';
    return null;
  };
  const target=e=>e.target instanceof Element?e.target.closest(control)||
    (s.stage==='audience'?e.target.closest('.cdk-overlay-backdrop'):null):null;
  const pointer=e=>{
    const n=target(e);
    const kind=action(n);
    if(!e.isTrusted||e.button!==0||e.ctrlKey||e.metaKey||e.altKey||!kind){
      if(e.type==='click'){
        state.denied++;
        const reason=!e.isTrusted?'untrusted':e.button!==0||e.ctrlKey||e.metaKey||e.altKey?'gesture':
          !n?'no_control':!safe(n)?'protected_or_disabled':!root.contains(n)?'outside_scope':
          s.stage==='schedule'?'schedule_control':toolbar(n)?'gallery_toolbar':
          inGallery(n)?'gallery_control':'unrelated_content';
        count(state.rejected,reason);
      }
      return block(e);
    }
    if(e.type==='click'){
      count(state.allowed,kind);
      if(kind==='menu')state.menu={trigger:n,approved:approvedCard(n),prior:menus()};
      if(['use','apply'].includes(kind)){state.changed=true;state.applied=true;}
      if(['mode','calendar','calendar_open','dismiss'].includes(kind))state.changed=true;
    }
  };
  for(const event of ['pointerdown','pointerup','mousedown','mouseup','click','dblclick','auxclick','contextmenu'])
    listen(event,pointer);
  for(const event of ['drop','submit'])listen(event,block);
  listen('keydown',e=>{
    const kind=action(target(e));
    if(s.stage==='audience'){
      if(e.key==='Escape'&&live()&&!state.closed)state.changed=true;
      else if(e.key!=='Tab')block(e);
      return;
    }
    if(['Tab','Escape','PageUp','PageDown'].includes(e.key))return;
    if(!kind&&(target(e)||!['ArrowDown','ArrowUp','Home','End'].includes(e.key)))return block(e);
    if(e.key==='Enter'&&kind==='search'&&search(target(e))&&![s.name,s.id].includes(e.target.value))block(e);
  });
  listen('beforeinput',e=>{
    const n=target(e),kind=action(n);
    const deny=()=>{state.inputBlocked++;block(e);};
    if(!e.isTrusted||!kind)return deny();
    if(kind==='schedule_input'){
      const approved=n.type==='date'?s.date:n.type==='time'?s.time:null;
      if(!approved)return deny();
      const start=n.selectionStart??0,end=n.selectionEnd??n.value.length;
      const next=n.value.slice(0,start)+(typeof e.data==='string'?e.data:'')+n.value.slice(end);
      if(!approved.startsWith(next))return deny();
      return;
    }
    if(kind!=='search'||!search(n))return deny();
    if(e.inputType.startsWith('delete'))return;
    if(typeof e.data!=='string')return deny();
    const next=n.value.slice(0,n.selectionStart??n.value.length)+e.data+n.value.slice(n.selectionEnd??n.value.length);
    if(![s.name,s.id].some(v=>v.toLowerCase().startsWith(next.toLowerCase())))deny();
  });
  listen('change',e=>{
    const n=target(e),kind=action(n);
    if(!['schedule_input','mode','calendar','search'].includes(kind))return block(e);
    if(kind==='schedule_input'&&n.value!==(n.type==='date'?s.date:n.type==='time'?s.time:null)){
      state.changed=true;count(state.rejected,'unapproved_schedule_value');return block(e);
    }
    state.changed=true;
  });
  listen('input',e=>{if(action(target(e))==='schedule_input')state.changed=true;});
  state.release=()=>{controller.abort();delete window.__netcoreSMSHandoff;};
  window.__netcoreSMSHandoff=state;
  return true;
})"""


async def resume_after_operator(executor, console, seconds):
    from modules.sms.workflow import record_campaign_readback, verified_stage

    await executor.authorize_shared_write()
    stage = executor.stage
    if stage not in {'audience', 'content', 'schedule'}:
        return False
    if stage == 'schedule':
        from modules.sms.schedule import require_schedule_ready
        await require_schedule_ready(executor)
    facts, document = await executor.snapshot()
    scope = facts.get('discovery_anchor') or facts.get('observation_anchor')
    fields = {name: field.get('matched') for name, field in facts['fields'].items()}
    if not scope or not facts['stage_visible']:
        return False
    payload = executor.payload
    settings = {'scope': scope, 'stage': stage, 'name': payload.template, 'id': str(payload.template_id)}
    if stage == 'audience':
        picker = facts['fields'].get('include_audience', {})
        if not fields.get('include_audience') or not fields.get('audience_type') or not picker.get('popup'):
            return False
        instruction = ('Close the open audience picker with Escape or its backdrop. '
                       'Leave the approved audience selected.')
        calendar_view = 'null'
    elif all(fields.values()):
        return False
    elif stage == 'content':
        verified = executor.last_readbacks.get(stage, {}).get('fields', {})
        if unresolved_prerequisites('template', verified) or unresolved_prerequisites('template', fields):
            return False
        instruction = (f'Search for {payload.template}, open the three-dot menu on Template ID '
                       f'{payload.template_id}, and select Use.')
        calendar_view = 'null'
    else:
        from modules.sms.executor import schedule_calendar_view

        when = verify_future_schedule(schedule=payload.schedule_datetime)
        instruction = ('Select Send Later and apply ' + when.strftime('%d %B %Y at %H:%M ')
                       + payload.timezone + '. Leave the schedule summary visible.')
        settings.update(year=when.year, hour=when.hour, minute=when.minute, deadline=int(when.timestamp() * 1000),
                        date=when.date().isoformat(), time=when.strftime('%H:%M'),
                        months=[calendar.month_name[when.month].lower(), calendar.month_abbr[when.month].lower()],
                        zones=[payload.timezone, 'Asia/Calcutta'])
        calendar_view = schedule_calendar_view(when)
    browser = executor.browser
    identity = await observed_node(browser, scope)
    if await console.confirm_sms_handoff(stage, instruction, 90) != 'yes':
        return False
    await executor.authorize_shared_write()
    if await executor.protect() != document or await observed_node(browser, scope) != identity:
        raise V2Stop('SMS_HANDOFF_SCOPE_CHANGED', owner='browser', unsafe=True)
    executor.ensure_persistence_claim(f'OPERATOR_{stage.upper()}_FIELD_EVENT')
    surface = SURFACE.replace('CONFIG', json.dumps(executor.surface_config()))
    if not await browser.page.evaluate(f'{HANDOFF_GUARD}({json.dumps(settings)},()=>{surface},()=>{calendar_view})'):
        raise V2Stop('SMS_HANDOFF_GUARD_UNVERIFIED', owner='authorization', unsafe=True)
    browser.trace.agent_event('sms_operator_handoff', role='controller', stage=stage, status='AUTHORIZED',
                              timeout_seconds=seconds)
    executor.operator_assisted = True
    if stage == 'schedule':
        executor.operator_schedule_readback = True
    graph_timeout = getattr(browser, 'sms_session_timeout', None)
    graph_deadline = graph_timeout.when() if graph_timeout else None
    if graph_deadline is not None:
        # One console extension is possible. Only actual operator wait is credited.
        graph_timeout.reschedule(graph_deadline + seconds * 2)
    started = monotonic()
    try:
        confirmed = await console.confirm_sms_handoff(stage, instruction, seconds, done=True)
    finally:
        elapsed = monotonic() - started
        browser.started += elapsed
        if graph_deadline is not None and not graph_timeout.expired():
            graph_timeout.reschedule(graph_deadline + elapsed)
    try:
        receipt = await browser.page.evaluate(r'''(()=>{
          const guard=window.__netcoreSMSHandoff;
          if(!guard)return null;
          guard.closed=true;
          return {changed:guard.changed,applied:guard.applied,denied:guard.denied,
            allowed:guard.allowed,rejected:guard.rejected,input_blocked:guard.inputBlocked};
        })()''')
    except Exception as error:
        if confirmed != 'timeout':
            raise
        browser.trace.agent_event('sms_handoff_guard_receipt_unavailable', role='controller', stage=stage,
                                  error_type=type(error).__name__)
        receipt = None
    if receipt:
        browser.trace.agent_event('sms_handoff_interaction_summary', role='observer', stage=stage,
                                  allowed=receipt['allowed'], rejected=receipt['rejected'],
                                  denied_clicks=receipt['denied'], blocked_input_events=receipt['input_blocked'])
    if confirmed == 'timeout':
        raise V2Stop('SMS_OPERATOR_HANDOFF_TIMEOUT', owner='operator', unsafe=not receipt or receipt['changed'])
    if confirmed != 'yes':
        raise V2Stop('SMS_OPERATOR_HANDOFF_DECLINED', owner='operator', unsafe=not receipt or receipt['changed'])
    if not receipt:
        raise V2Stop('SMS_HANDOFF_SCOPE_CHANGED', owner='browser', unsafe=True)
    # PowerShell receives the confirmation before the operator can refocus Chrome.
    # No action resumes until the original owned document is again verified.
    for attempt in range(16):
        try:
            current = await executor.protect()
            break
        except TabProtectionError as error:
            if (attempt == 15 or error.code != 'OPERATOR_CONFIRMED_TAB_OR_SESSION_CHANGED'
                    or not executor.binding.same_owning_session(browser.guard)):
                raise
            await asyncio.sleep(.5)
    if current != document:
        raise V2Stop('SMS_HANDOFF_SCOPE_CHANGED', owner='browser', unsafe=True)
    proof = await record_campaign_readback(executor, settle=True)
    matched = bool(verified_stage(proof))
    if stage == 'audience' and matched:
        current_facts, current = await executor.snapshot()
        picker = current_facts['fields'].get('include_audience', {})
        matched = (current == document and picker.get('matched') is True
                   and not picker.get('popup') and not picker.get('expanded'))
    browser.trace.agent_event('sms_operator_handoff_readback', role='observer', stage=stage,
                              verified=matched, apply_dispatched=receipt['applied'], denied=receipt['denied'])
    if not matched:
        raise V2Stop('SMS_OPERATOR_HANDOFF_READBACK_UNVERIFIED', owner='observer', unsafe=receipt['changed'])
    released = await browser.page.evaluate(r'''(()=>{
      const guard=window.__netcoreSMSHandoff;
      if(!guard?.closed)return false;
      guard.release();return true;
    })()''')
    if not released or await executor.protect() != document:
        raise V2Stop('SMS_HANDOFF_SCOPE_CHANGED', owner='browser', unsafe=True)
    executor.last_blocker = None
    return True
