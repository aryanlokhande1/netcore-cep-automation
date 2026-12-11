"""Connects the shared generic browser tools (``browser/capabilities.py``) to the segment workflow.

It supplies which controls each field may touch, the page words the Doer may be shown, and the Observer readback.
Nothing here can save anything: the controls that do (the create form's save button, the file input and NEXT STEP)
are never offered, and the generic tools refuse them by name as well.
"""
import asyncio
from time import monotonic

from langchain_core.tools import StructuredTool

from browser.stagehand_client import BrowserBudgetExceeded
from modules.segment.contract import PREREQUISITES, PUBLIC_LABELS, STAGES, WRITABLE, approved_texts
from modules.whatsapp.contract import V2Stop

GENERIC_TOOLS = frozenset({'browser_observe', 'browser_inspect', 'browser_scroll', 'browser_wait', 'browser_click',
                           'browser_type', 'browser_hover', 'browser_key'})


class SegmentCapabilityAdapter:
    """Mixin for ``modules.segment.tools.SegmentTools``."""

    capabilities = None

    # ----- identity, scope and vocabulary -----------------------------------------------------

    def capability_code(self, code):
        return 'SEGMENT_' + code

    async def capability_document(self):
        return await self.protect()

    def capability_read_only(self):
        return self.stage not in ('setup', 'audience', 'content') or bool(self.stop) or self.pending

    def capability_stage_fields(self):
        return tuple(name for name in self.stage_fields.get(self.stage, ()) if name in WRITABLE)

    def capability_stage_names(self):
        return STAGES

    def capability_approved_texts(self):
        return approved_texts(self.payload, list_id=self.observer.list_id)

    def capability_public_labels(self):
        return PUBLIC_LABELS

    def capability_same_document(self, before, after):
        """The pages are one application: moving between them keeps the document and changes its address.
        Both addresses were checked against the allowed pages by protect()."""
        return self.stage != 'entry' and before[:-1] == after[:-1]

    # ----- ownership --------------------------------------------------------------------------

    async def capability_action_targets(self, field, document):
        return (await self.capability_field_targets(field, document))['targets']

    async def capability_field_targets(self, field, document):
        from browser.capabilities import Recoverable

        if field not in self.capability_stage_fields():
            raise Recoverable('SEGMENT_BROWSER_FIELD_NOT_WRITABLE_IN_STAGE', field=field)
        facts, current = await self.observer.sample()
        if current[:-1] != document[:-1]:
            raise V2Stop('SEGMENT_STAGE_DOCUMENT_CHANGED', owner='browser', unsafe=True)
        readback = self.observer.readback(facts)
        if not readback['visible']:
            raise Recoverable('SEGMENT_BROWSER_FIELD_SCOPE_UNVERIFIED', field=field)
        if any(readback['fields'].get(name) is False for name in PREREQUISITES.get(field, ())):
            raise Recoverable('SEGMENT_BROWSER_FIELD_PREREQUISITE_UNVERIFIED', field=field)
        controls, targets, pending = facts['controls'], {}, []

        def add(key, part, purpose):
            if key in controls:
                targets[controls[key]] = {'part': part, 'values': None, 'purpose': purpose}
            return key in controls

        if readback['fields'].get(field) is True:
            pending.append('ALREADY_VERIFIED')
        elif field == 'list_search':
            by = 'the List ID' if self.observer.list_id else 'the exact list name'
            if add('search_input', 'search', f'list search: fill {by}, then press Enter in it'):
                pending.append({None: 'OPEN_SEARCH', 'empty': 'TYPE_THE_APPROVED_SEARCH_TEXT',
                                'other': 'REPLACE_WITH_THE_APPROVED_SEARCH_TEXT'}.get(
                                    (facts.get('lists') or {}).get('search'), 'PRESS_ENTER_THEN_OBSERVE'))
            elif not add('search_open', 'widget', 'icon that opens the list search'):
                pending.append('SEARCH_NOT_RECOGNIZED')
        elif field in ('list_name', 'list_description'):
            key = 'create_name' if field == 'list_name' else 'create_description'
            if not add(key, 'commit', 'create form input: fill the approved value'):
                pending.append('CREATE_FORM_NOT_OPEN_USE_ADVANCE_SEGMENT')
        elif field == 'add_contacts':
            if add('menu_add_contacts', 'widget', 'the Add contacts item of the open actions menu: click once'):
                pending.append('ACTIONS_MENU_IS_OPEN')
            elif not add('row_menu', 'widget', "this list's own actions button: hover it first, then click"):
                pending.append('LIST_ROW_NOT_SHOWN')
        elif field in ('contact_type', 'upload_method'):
            if not add('identified' if field == 'contact_type' else 'bulk', 'commit', 'radio choice: click once'):
                pending.append('ADD_CONTACTS_DRAWER_NOT_OPEN')
        elif field == 'fix_typos':
            if not add('fix_typos', 'commit', 'switch: click once, it differs from the approved state'):
                pending.append('UPLOAD_OPTIONS_NOT_SHOWN')
        return {'targets': targets, 'pending': pending}

    # ----- independent Observer ---------------------------------------------------------------

    def capability_verified_fields(self):
        last = self.observer.last
        return dict(last.get('fields', {})) if last.get('stage') == self.stage else {}

    def capability_field_status(self):
        last = self.observer.last
        if last.get('stage') != self.stage or not last.get('visible'):
            return None
        return {name: 'VERIFIED' if ok else 'VALUE_NOT_VERIFIED' if name in last['bound_controls']
                else 'CONTROL_UNRECOGNIZED' for name, ok in last['fields'].items()}

    async def capability_readback(self, *, settle_field=None):
        facts = await self.read()
        # A search needs two equal reads of a reloaded table, so it always gets a short settling time.
        field = settle_field or ('list_search' if facts['fields'].get('list_search') is False else None)
        deadline = monotonic() + (4 if settle_field else 2)
        while field and facts['fields'].get(field) is not True and monotonic() < deadline and not self.stop:
            await asyncio.sleep(.4)
            facts = await self.read()
        return dict(facts['fields']) if facts['visible'] else {}

    # ----- interactions (none of them saves anything) -----------------------------------------

    async def capability_authorize_write(self):
        if self.capability_read_only():
            raise V2Stop('SEGMENT_INTERACTION_NOT_AUTHORIZED', owner='authorization')
        await self.protect()

    async def capability_dispatch(self, prepare, *, field, tool, interaction):
        document = await self.protect()
        operation = await prepare()
        self.count_action()
        self.event('dispatch', field=field, operation=interaction, tool=tool, source='generic_capability')
        self.interacting = True
        try:
            await operation()
        except Exception:
            raise V2Stop('SEGMENT_INTERACTION_INTERRUPTED', owner='browser', unsafe=True) from None
        await asyncio.sleep(.4)
        if (await self.protect())[:-1] != document[:-1]:
            raise V2Stop('SEGMENT_STAGE_DOCUMENT_CHANGED', owner='browser', unsafe=True)
        await self.refuse_unclaimed_writes()

    def capability_finish_write(self):
        self.interacting = False
        self.revision += 1

    async def capability_visual_anchor(self):
        return None

    async def capability_screenshot(self, selector, *, stage_view):
        return None                              # pages may show contact data: never captured

    def capability_last_capture_gap(self):
        return 'SEGMENT_SCREENSHOTS_ARE_NOT_TAKEN'

    # ----- registration -----------------------------------------------------------------------

    def capability_tools(self):
        fields = tuple(name for names in self.stage_fields.values() for name in names if name in WRITABLE)
        return [StructuredTool.from_function(
            coroutine=self._guarded(tool.name, tool.coroutine), name=tool.name, args_schema=tool.args_schema,
            description=tool.description.replace('advance_sms_stage', 'advance_segment'))
            for tool in self.capabilities.registered_tools(fields=fields) if tool.name in GENERIC_TOOLS]

    def _guarded(self, name, coroutine):
        async def invoke(**arguments):
            if self.stop:
                return self.stop
            if self.stage == 'entry':
                return {'ok': False, 'code': 'SEGMENT_TOOL_OUTSIDE_STAGE', 'next': 'open_segment_lists'}
            try:
                return await coroutine(**arguments)
            except V2Stop as error:
                code, owner, unsafe = error.code, error.owner, error.unsafe
            except BrowserBudgetExceeded as error:
                code, owner, unsafe = error.code, 'browser', True
            except (TypeError, AttributeError, KeyError, NameError, NotImplementedError):
                code, owner, unsafe = 'CODE_FIX_REQUIRED', 'executor', True
            except Exception as error:
                code, owner, unsafe = 'SEGMENT_BROWSER_ACTION_FAILED_' + type(error).__name__.upper(), 'browser', True
            return self.halt(code, owner, unsafe, operation=name, field=arguments.get('field'))
        return invoke
