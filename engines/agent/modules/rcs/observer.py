"""Read-only verification for the protected RCS campaign."""
import asyncio
import json

from time import monotonic

from stagehand.rpc_client import RPCError

from browser.observed_control import protected_document
from browser.protected_tabs import bound_tab_observable
from modules.rcs.channel_profile import RCS
from modules.rcs.contract import tenant_route
from modules.rcs.surface import SURFACE
from modules.whatsapp.browser_baseline import reject_security_negatives
from modules.whatsapp.contract import V2Stop
from modules.whatsapp.destination import cdp_frame_url, navigation_url_difference
from modules.whatsapp.schedule_draft import _parse_display, _zone_matches


# A read-only observation is repeated at most this many times when its document changes during the read.
SAMPLE_ATTEMPTS = 4
# protect() never declares a document incoherent on fewer samples than this, however long one sample took. Live
# 0df2280f and 91ac466c (WhatsApp, 2026-12-14): one sample on the newly opened Setup page outlasted the whole 1-second
# window while the application settled its URL, and that single read became an unsafe stop. Every check still runs on
# every sample, and a document that stays incoherent for all of them still stops.
MIN_PROTECT_SAMPLES = 3
_CONTEXT_LOST = ('execution context was destroyed', 'cannot find context with specified id',
                 'execution context is not available')


def context_lost(error):
    """The page's execution context disappeared with its document (a navigation or document swap)."""
    return any(text in str(error).casefold() for text in _CONTEXT_LOST)


def preview_display(fields, diagnostics):
    """Per Preview field: MATCH, MISMATCH (one value read, not the approved one), UNREADABLE (a label is displayed
    but no single value was read) or NOT_DISPLAYED. Diagnostics only; ``fields`` alone decides verification."""
    rows = (diagnostics or {}).get('rows') or {}
    out = {}
    for key, ok in fields.items():
        row = rows.get(key) or {}
        out[key] = ('MATCH' if ok else 'NOT_DISPLAYED' if not row.get('labels') and not row.get('distinct_values')
                    else 'MISMATCH' if row.get('distinct_values') == 1 else 'UNREADABLE')
    return out


class Observer:
    channel = RCS

    def __init__(self, browser, binding, payload, *, dashboard, channel=RCS):
        self.channel = channel
        self.browser = browser
        self.binding = binding
        self.dashboard = dashboard
        self.page = browser.page
        self.stop_code = None
        self.coherence = []
        self.last_coherent_document = None
        self.payload = payload
        self.browser.setup_binding = binding
        self.browser.setup_page = browser.page
        self.blank_document = protected_document(browser)
        self.session = self.blank_document[:3]
        previous = browser.guard.navigation_observer

        def watch_navigation(kind, session, url, **kwargs):
            if (session == binding.session and not self.stop_code and url != 'about:blank'
                    and kind in ('DOCUMENT_REQUEST', 'DOCUMENT_COMMITTED', 'SAME_DOCUMENT_NAVIGATION')
                    and not tenant_route(url)):
                self.stop_code = self.channel.c('CAMPAIGN_TENANT_OR_ORIGIN_CHANGED')
            if previous:
                previous(kind, session, url, **kwargs)

        browser.guard.navigation_observer = watch_navigation
        self.stage = 'entry'
        self.original_ttl = None
        self.original_ttl_mode = None
        self.last = {}
        self.schedule_document = None
        self.schedule_seen_at = None
        self.schedule_signature = None
        self.schedule_unchanged_since = None

    def owned_tab_current(self):
        browser = self.browser
        return (browser.page is self.page and browser.setup_page is self.page
                and browser.setup_binding is self.binding and browser.browser is self.dashboard.browser
                and self.dashboard.same_owning_session(browser.guard) and not self.stop_code
                and bound_tab_observable(browser.guard, self.binding))

    def coherence_event(self, state, failed, **details):
        facts = {'stage': self.stage, 'status': state, 'failed_predicates': failed, **details}
        ref = self.browser.trace.agent_event(self.channel.kind('document_coherence'), role='observer', **facts)
        self.coherence.append({'evidence_ref': ref, **facts})

    def require_owned(self):
        if self.stop_code:
            self.coherence_event('STOP', ['campaign_tenant_and_origin_retained'], code=self.stop_code)
            raise V2Stop(self.stop_code, owner='authorization', unsafe=True)
        if not self.owned_tab_current():
            self.coherence_event('STOP', ['confirmed_dashboard_and_campaign_target_retained'])
            raise V2Stop(self.channel.c('PROTECTED_TAB_OWNERSHIP_CHANGED'), owner='browser', unsafe=True)

    async def document_url(self):
        try:
            return await self.page.evaluate('location.href')
        except RPCError as error:
            if context_lost(error):
                return None
            raise

    async def protect(self, *, allow_source=None, settling=False):
        browser = self.browser
        started = monotonic()
        deadline = started + (8 if settling else 1)
        prior_failure = None
        samples = 0
        while True:
            samples += 1
            self.require_owned()
            await browser.guard.ensure_observable()
            browser.budget()
            before = protected_document(browser)
            # Stagehand's cached URL can omit the fragment on both initial navigation and SPA transitions.
            first = await self.document_url()
            response = await browser.guard.send('Page.getFrameTree', session=before[1])
            frame = response.get('frameTree', {}).get('frame', {})
            frame_url = cdp_frame_url(frame)
            active = await browser.browser.context.active_page()
            last = await self.document_url()
            self.require_owned()
            if not active or active.page_id != self.page.page_id:
                self.coherence_event('STOP', ['sdk_campaign_tab_active'])
                raise V2Stop(self.channel.c('CAMPAIGN_TAB_NOT_ACTIVE'), owner='browser', unsafe=True)
            differences = navigation_url_difference(last, frame_url) if last != frame_url else []
            observed_url = frame_url
            if differences == ['fragment'] and first == last and frame.get('id') == before[4]:
                # Chromium's frame tree can lag a same-document fragment update.
                # Read location in the bound top-level document and keep the frame and loader checks.
                result = await browser.guard.send('Runtime.evaluate', {
                    'expression': 'location.href', 'returnByValue': True,
                }, before[1])
                observed_url = result.get('result', {}).get('value')
            for address in (first, last, frame_url, observed_url):
                if address and address != 'about:blank' and not (
                        tenant_route(address) and browser.policy.permits(address)):
                    self.coherence_event('STOP', ['tenant_and_origin_match'])
                    raise V2Stop(self.channel.c('PROTECTED_ROUTE_CHANGED'), owner='authorization', unsafe=True)

            entry = self.stage == 'entry'
            route_ok = bool(last) and (
                last == 'about:blank' if entry else self.channel.campaign_route(last, self.stage) or last == allow_source)
            after = protected_document(browser)
            checks = {
                'owned_campaign_target_session_generation': before[:3] == after[:3] == self.session,
                'protected_document_stable': before == after,
                'sdk_document_url_available': bool(first and last),
                'sdk_url_stable': first == last,
                'cdp_top_frame_url_present': bool(frame_url),
                'sdk_and_cdp_document_url_agree': bool(observed_url) and last == observed_url,
                'cdp_top_frame_id_matches': bool(frame.get('id')) and frame['id'] == before[4],
                'cdp_loader_id_matches': (frame.get('loaderId') or None) == before[5],
                'approved_stage_route': route_ok,
                'expected_blank_or_committed_document': (before == self.blank_document) == entry,
            }
            failed = [name for name, passed in checks.items() if not passed]
            if not failed:
                if not entry:
                    await reject_security_negatives(browser)
                    self.require_owned()
                    if protected_document(browser) != before or await self.document_url() != last:
                        failed = ['document_stable_during_security_read']
                if not failed:
                    document = (*before, last)
                    if prior_failure is not None:
                        self.coherence_event('STABILIZED', [], previous_failed_predicates=prior_failure,
                                             samples=samples, elapsed_ms=round(1000 * (monotonic() - started)))
                    elif self.last_coherent_document != document:
                        self.coherence_event('BOUND', [], generation=before[2], document_generation=before[3])
                    self.last_coherent_document = document
                    return document
            if failed != prior_failure:
                self.coherence_event('WAIT_READ_ONLY', failed, sdk_cdp_url_differences=differences,
                                     read_differences=navigation_url_difference(first, last) if first != last else [],
                                     samples=samples, elapsed_ms=round(1000 * (monotonic() - started)))
                prior_failure = failed
            if monotonic() >= deadline and samples >= MIN_PROTECT_SAMPLES:
                self.coherence_event('STOP', failed, code=self.channel.c('PROTECTED_DOCUMENT_NOT_COHERENT'),
                                     samples=samples, elapsed_ms=round(1000 * (monotonic() - started)),
                                     read_differences=navigation_url_difference(first, last) if first != last else [])
                raise V2Stop(self.channel.c('PROTECTED_DOCUMENT_NOT_COHERENT'), owner='browser', unsafe=True)
            await asyncio.sleep(.25)

    async def sample(self, *, picker=None, allow_source=None):
        """One coherent read: facts evaluated in a document that protect() admitted before and after the read.

        Read-only. If the owned tab's document changed during the read (an application document swap or a
        same-tab route settle: live f0b60549 / 8c800f3a, a frame swap right after Setup navigation), the read is
        repeated on the newly protected document a bounded number of times instead of ending the run: nothing was
        dispatched, and every check on ownership, tenant, origin and route still runs through protect() on each
        attempt. Callers that compare documents after an action still see the change, since the returned pair is
        the newly protected document and the facts read in it."""
        channel = self.channel
        settings = {'stage': self.stage, 'fields': channel.stage_fields[self.stage],
                    'values': channel.approved_values(self.payload), 'picker': picker,
                    'setup_anchor': list(channel.setup_anchor), 'summary_labels': dict(channel.summary_labels),
                    'preview_headings': list(channel.preview_headings), 'ttl': channel.ttl,
                    'preview_optional': list(channel.preview_optional),
                    'preview_name_scope': channel.preview_name_scope}
        script = SURFACE.replace('SETTINGS', json.dumps(settings))
        for attempt in range(SAMPLE_ATTEMPTS):
            document = await self.protect(allow_source=allow_source)
            try:
                facts = await self.browser.page.evaluate(script)
            except RPCError as error:
                # The read's execution context went away with its document; anything else is not a document swap.
                if attempt + 1 >= SAMPLE_ATTEMPTS or not context_lost(error):
                    raise
                self.coherence_event('RESAMPLE', ['observation_context_retained'], attempt=attempt + 1)
                await asyncio.sleep(.25)
                continue
            if document == await self.protect(allow_source=allow_source):
                break
            if attempt + 1 >= SAMPLE_ATTEMPTS:
                raise V2Stop(self.channel.c('OBSERVATION_DOCUMENT_CHANGED'), owner='browser', unsafe=True)
            self.coherence_event('RESAMPLE', ['document_stable_during_observation'], attempt=attempt + 1)
            await asyncio.sleep(.25)
        if facts['duplicate']:
            raise V2Stop(self.channel.c('DUPLICATE_CAMPAIGN_NAME'), owner='application', unsafe=True)
        return facts, document

    @staticmethod
    def selected(facts, field):
        return facts['fields'].get(field, {}).get('selected') is True

    def schedule_readiness(self, facts, document):
        now = monotonic()
        row = facts['fields'].get('send_later', {})
        loading = facts['schedule_loading']
        bound = bool(facts['visible_stage'] and row.get('target'))
        if document != self.schedule_document:
            self.schedule_document = document
            self.schedule_seen_at = now
            self.schedule_signature = None
        signature = None
        if bound and not loading:
            # Size, not position: live cefbef90 container scrolling moved the settled control and reset readiness,
            # which left an applied, verified schedule unchecked and reported unresolved.
            rect = tuple(round(row['rect'][key]) for key in ('width', 'height') if key in row['rect'])
            signature = (row['control'], row['target'], row['selected'], rect)
        if signature != self.schedule_signature or self.schedule_unchanged_since is None:
            self.schedule_signature = signature
            self.schedule_unchanged_since = now
        elapsed = now - self.schedule_seen_at
        stable = signature is not None and now - self.schedule_unchanged_since >= .25
        return {'ready': elapsed >= 5.0 and stable, 'control_bound_enabled': bound, 'stable': stable,
                'loading': loading, 'settle_elapsed_seconds': round(elapsed, 3)}

    def readback(self, facts):
        channel = getattr(self, 'channel', RCS)  # RCS unless bound (doubles may omit it)
        fields = {key: self.selected(facts, key) for key in channel.stage_fields[self.stage]}
        summary = {key: value for key, value in facts['summary'].items() if key in fields}
        result = {'stage': self.stage, 'visible': facts['visible_stage'], 'fields': fields,
                  'bound_controls': list(facts['fields']), 'summary': summary,
                  'message_populated': facts['message_populated'], 'validation_count': facts['validation_count'],
                  'summary_status': {key: value for key, value in facts['summary_status'].items() if key in fields},
                  'ga_diagnostics': facts['ga_diagnostics'],
                  **({'switch_diagnostics': facts['switch_diagnostics']} if facts.get('switch_diagnostics') else {}),
                  'setup_popup_count': facts['popup']['count']}
        self.last = result
        return result

    def ttl_expiry(self, raw):
        from datetime import datetime
        import re

        if not isinstance(raw, str) or len(raw) > 72 or not re.search(r'[ T]\d{1,2}:\d\d', raw):
            return None
        parsed = _parse_display(raw)
        if parsed:
            return parsed
        try:
            return datetime.fromisoformat(raw)
        except ValueError:
            return None

    def ttl_check(self, facts, scheduled, *, remember=False):
        """Read the actual owned expiry (or its labeled Summary row); never derive it from duration help text."""
        import re

        state = facts.get('ttl_state') or {'status': 'SECTION_MISSING'}
        result = {'status': state['status'], **state.get('diagnostics', {}), 'mode': state.get('mode')}
        summary_ttl = (facts.get('summary_rows') or {}).get('ttl')
        if state['status'] != 'BOUND':
            # Live 9453a84f: the TTL section showed its selected default mode but bound no expiry control, while the
            # labeled Summary "Time to live" row displayed the expiry. With exactly one configuration and its default
            # mode selected, that labeled row is the readback; it must equal the value read at Schedule readiness.
            diagnostics = state.get('diagnostics', {})
            if (state['status'] != 'CONTROL_MISSING' or diagnostics.get('configuration_count') != 1
                    or diagnostics.get('selected_mode_count') != 1 or not summary_ttl
                    or not re.fullmatch(r'specific date and time', state.get('mode') or '', re.I)):
                return result
            state = {**state, 'status': 'BOUND', 'value': summary_ttl}
            result = {**result, 'basis': 'SUMMARY_TTL_ROW'}
        raw = state.get('value')
        if not isinstance(raw, str) or not raw.strip():
            return {**result, 'status': 'VALUE_UNREADABLE'}
        # Retain date-shaped configuration text for parser diagnosis, never arbitrary input text.
        date_text = re.fullmatch(r'(?:[\d\s:/.,+TZ-]|Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|'
                                 r'Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|'
                                 r'Nov(?:ember)?|Dec(?:ember)?|AM|PM)+', raw, re.I)
        if len(raw) <= 72 and date_text:
            result['displayed_value'] = raw
        # Only the date control's value reaches the parser, never surrounding prose.
        expiry = self.ttl_expiry(raw)
        if expiry is None:
            date_shape = re.fullmatch(r'(?:[A-Za-z]{3,9} \d{1,2}, \d{4}|\d{1,2} [A-Za-z]{3,9} \d{4}|'
                                     r'\d{4}-\d\d-\d\d)[ T]+\d{1,2}:\d\d.*', raw)
            return {**result, 'status': 'EXPIRY_INVALID' if date_shape else 'FORMAT_UNSUPPORTED',
                    'value_length': len(raw)}
        aware = expiry.replace(tzinfo=scheduled.tzinfo) if expiry.tzinfo is None else expiry
        if aware <= scheduled:
            return {**result, 'status': 'EXPIRY_INVALID', 'expiry': expiry.isoformat()}
        if self.original_ttl is not None and (expiry != self.original_ttl or state.get('mode') != self.original_ttl_mode):
            return {**result, 'status': 'DEFAULT_CHANGED', 'expiry': expiry.isoformat()}
        if remember and self.original_ttl is None:
            self.original_ttl = expiry
            self.original_ttl_mode = state['mode']
        return {**result, 'status': 'VERIFIED', 'expiry': expiry.isoformat()}

    def preview(self, facts, scheduled):
        rows = facts['preview']
        fields = {key: rows.get(key) is True for key in self.channel.preview_required}
        setup_fields = self.channel.preview_optional
        earlier = [key for key in setup_fields if rows.get(key) is None]
        # Text read under a schedule or TTL label that is not a date and time is not a value of that field (the
        # "Schedule" section heading matches the schedule label and its inline row can return the whole section's
        # text): it is unreadable, not a mismatch. A readable date that differs still fails.
        unreadable = [key for key in ('schedule', 'ttl') if key in setup_fields and key not in earlier
                      and self.ttl_expiry(rows.get(key)) is None]
        earlier += unreadable
        fields.update({key: rows[key] is True for key in setup_fields if key not in earlier})
        for key, check in (('schedule', lambda raw: _parse_display(raw) == scheduled.replace(tzinfo=None)),
                           ('timezone', lambda raw: _zone_matches(raw, self.payload['schedule']['timezone']))):
            if key not in earlier:  # an undisplayed optional row keeps its Schedule-stage readback
                fields[key] = check(rows.get(key))
        ttl = self.ttl_expiry(rows.get('ttl')) if self.channel.ttl else None
        if self.channel.ttl and 'ttl' not in earlier:
            # A displayed TTL must be the default expiry read and retained at Schedule.
            fields['ttl'] = self.original_ttl is not None and ttl == self.original_ttl
        missing = sorted(field for field, ok in fields.items() if not ok)
        # Separate Preview predicates (route arrival is added by the caller from the protected URL check):
        # page_ready = final action rendered without Save and Preview; campaign identity = this identified Preview
        # displays exactly the approved campaign name. Neither is field verification.
        return {'stage': 'preview', 'visible': facts['visible_stage'], 'fields': fields,
                'page_ready': facts.get('preview_ready') is True,
                'campaign_identity_verified': bool(facts['visible_stage']) and fields.get('campaign_name') is True,
                'ttl': ttl.isoformat() if ttl else None, 'unverified_fields': missing,
                'not_displayed_at_preview': earlier, 'unreadable_at_preview': unreadable,
                'preview_verified': facts['visible_stage'] and not missing,
                'display': preview_display(fields, facts.get('preview_diagnostics')),
                'preview_diagnostics': facts.get('preview_diagnostics')}
