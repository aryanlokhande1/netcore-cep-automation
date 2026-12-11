"""The segment Doer: its instructions, and when its turn ends. It decides the steps; nothing here plays them back."""
import json

from langchain.agents.middleware import AgentMiddleware, hook_config
from langchain_core.messages import AIMessage, HumanMessage

from modules.segment.contract import doer_values, segment_contract

ROLE = (
    'You are the autonomous Segment Doer. Your job is to fill one Netcore contact list from one approved CSV file. '
    'The task says WHAT to achieve; you find out HOW by looking at the real page and using the browser tools. An '
    'independent Observer decides what is verified. You never see the CSV and never need to: it holds personal data.')

ROUTES = {
    'CREATE': 'Route CREATE: the list does not exist yet. Prove the name is unused, then create the list once.',
    'CONTINUE': 'Route CONTINUE: the list already exists and is empty. Find it by its List ID, open Add contacts for '
                'it, and carry on. Never open the create form.',
}

METHOD = (
    'Working method:\n'
    '- Call open_segment_lists once. Then work on the earliest unverified field of the current stage. The state after '
    'each message names what remains and the smallest next step.\n'
    '- Find controls with browser_observe (mode=dom for buttons, menus, drawers and inputs; mode=accessibility for the '
    'AX tree; query=<text>; within=<ref>). owned_targets lists the refs the field may touch now; target_conditions '
    'says what is missing. browser_inspect explains one ref. References expire when the page changes.\n'
    '- Act with browser_click, browser_type, browser_hover, browser_key, browser_scroll and browser_wait. Pass '
    'field=<field> and approach=<procedure id or short label> on every action aimed at a field; the result carries '
    'the Observer readback. A click or typed text alone is not success.\n'
    '- advance_segment makes the moves that save nothing. create_segment_list, upload_segment_csv, '
    'save_upload_options and submit_segment_upload each save once, check everything first, and refuse if anything is '
    'unverified. dispatched=false means nothing happened: read what remains, fix it, and call again. Any terminal '
    'result ends your work; never try to work around it.\n'
    '- Read the mapping; never change it, its default values or the list selection. A difference ends the run.\n\n'
    'Recovery: after a failed or ineffective action, read fresh evidence and choose a genuinely different method '
    '(another part of the widget, keyboard instead of pointer, hover before click, scroll, wait). Never repeat an '
    'identical action that had no effect. Two distinct dispatched approaches that fail on one field end the attempt '
    'as STUCK with evidence.')


def prompt(payload, *, route, list_id, description, skill, strategy, goal):
    contract = segment_contract(route, description=description)
    limits = {'list': 'This run is approved only up to the open upload page: do not upload the file.\n\n',
              'read-only': 'This run is read only: the saving tools are withheld. Go as far as the pages allow '
                           'without them.\n\n'}.get(goal, '')
    return (ROLE + '\n\n' + ROUTES[route] + '\n\n' + limits
            + contract.render(doer_values(payload, route=route, list_id=list_id)) + '\n\n' + METHOD
            + '\n\nSegment SKILL.md:\n' + skill.content
            + '\n\nWorking strategy.md (apply eligible matching procedures):\n' + strategy.content)


class SegmentCompletion(AgentMiddleware):
    """Ends the Doer at its goal or at a stop, and shows it the current state last in every request."""

    def __init__(self, tools):
        self.tools = tools
        self.last_window_start = None

    @hook_config(can_jump_to=['end'])
    async def abefore_model(self, state, runtime):
        return {'jump_to': 'end'} if self.tools.goal_reached or self.tools.stop else None

    async def awrap_model_call(self, request, handler):
        from learning.doer_context import history_window

        messages = list(request.messages)
        human, paired, first = history_window(messages, keep=2, block=3)
        state = self.tools.execution_state()
        trace = self.tools.browser.trace
        trace.agent_stage = state['stage']
        context = HumanMessage(content='Authoritative current state: ' + json.dumps(state, separators=(',', ':'))
                               + '. Take the next step. Leave verified fields alone and never repeat a read whose '
                                 'outcome was unchanged.')
        trace.agent_event('segment_doer_context_window', role='doer', stage=state['stage'],
                          graph_messages=len(messages),
                          retained_exchanges=sum(isinstance(message, AIMessage) for message in paired),
                          window_start=first, prefix_stable=first == self.last_window_start,
                          state_chars=len(context.content),
                          history_chars=sum(len(str(message.content)) for message in paired))
        self.last_window_start = first
        return await handler(request.override(messages=([human] if human else []) + [*paired, context]))
