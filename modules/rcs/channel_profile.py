"""Channel profile for the shared regular-campaign runtime (``modules/rcs``).

Netcore's RCS and WhatsApp "regular" campaigns share one creation shell: Setup, Audience, Content,
Schedule and Preview with a header Next Step / Save and Preview. The continuous Campaign Doer, the
independent Observer, the transition and claim guards and the shared Teacher in ``modules/rcs`` were
built on that shell (largely from WhatsApp's own recognition primitives). A ``RegularChannel`` supplies
only what differs per channel: payload fields and labels, route, approved values, the learning lineage,
the public tool names, the result-code prefix and the trace event namespace.

The runtime keeps canonical (RCS-spelled) internal tool names; ``public`` maps them to the channel's
advertised names at the Doer and evidence boundary. RCS is the identity mapping, so RCS behaviour and
evidence are unchanged.
"""

import sys
from dataclasses import dataclass, field
from typing import Callable, Mapping

CANONICAL_TOOLS = ('open_rcs_campaign', 'observe_rcs', 'set_rcs_field', 'rcs_picker', 'advance_rcs', 'rcs_pointer',
                   'read_rcs_application')


@dataclass(frozen=True)
class RegularChannel:
    name: str                      # display name, e.g. 'RCS', 'WhatsApp'
    code: str                      # result-code prefix, e.g. 'RCS', 'WHATSAPP'
    slug: str                      # tool, event and file namespace, e.g. 'rcs', 'whatsapp'
    fields: Mapping                # field name -> contract Field(stage, kind, labels)
    route: str                     # fixed approved create route
    campaign_route: Callable       # (url, stage) -> bool
    approved_values: Callable      # payload -> {field: approved value}
    setup_anchor: tuple            # fields whose bound controls identify the Setup form
    preview_required: tuple        # fields the Preview must display and match
    preview_optional: tuple = ()   # fields verified at Preview only when displayed
    read_only_fields: frozenset = frozenset()
    prerequisites: Mapping = field(default_factory=dict)
    summary_labels: Mapping = field(default_factory=dict)  # field -> Summary/Preview row labels
    preview_headings: tuple = ()
    ttl: bool = False              # RCS only: retained default TTL
    preview_name_scope: bool = False  # Preview rows scoped to the heading ancestor showing the campaign name
    shortcuts: bool = True         # advertise the composed RCS shortcuts (set_field/picker/pointer)
    tool_names: Mapping = field(default_factory=dict)
    # Workflow binding (lifecycle, grant, learning and evidence).
    state_root: Callable = None    # -> private state root (attempts, claims, locks); resolved at use
    learning: object = None        # LearningChannel-bound module (load_generic_strategy, save_revision, ...)
    contract: object = None        # browser.capabilities.ChannelContract
    contract_values: Callable = None
    load_payload: Callable = None  # (path, digest) -> (payload, digest); exact-byte grant
    approved_digest: str = None
    renewal_from: frozenset = frozenset()
    load_skill: Callable = None    # -> stable SKILL.md snapshot
    doer_prompt: Callable = None   # (attempt) -> system prompt; None keeps the RCS prompt
    handoff_command: str = None

    @property
    def state(self):
        return self.state_root()

    @property
    def evidence_file(self):
        return f'{self.slug}-attempt-evidence.json'

    @property
    def result_file(self):
        return f'{self.slug}-result.json'

    # ----- identity ----------------------------------------------------------------------------

    def c(self, suffix):
        """Channel result code, e.g. c('PREVIEW_VERIFIED') -> 'WHATSAPP_PREVIEW_VERIFIED'."""
        return f'{self.code}_{suffix}'

    def kind(self, suffix):
        """Trace event kind in this channel's namespace."""
        return f'{self.slug}_{suffix}'

    def tool(self, canonical):
        return self.tool_names.get(canonical, canonical)

    def public(self, value):
        """Canonical tool names -> this channel's advertised names (identity for RCS)."""
        if not self.tool_names:
            return value
        if isinstance(value, str):
            return self.tool_names.get(value, value)
        if isinstance(value, dict):
            return {key: self.public(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return type(value)(self.public(item) for item in value)
        return value

    @property
    def stages(self):
        order = ('setup', 'audience', 'content', 'schedule', 'preview')
        return {stage: tuple(name for name, spec in self.fields.items() if spec.stage == stage) for stage in order}

    @property
    def stage_fields(self):
        from dataclasses import asdict

        return {stage: {name: asdict(self.fields[name]) for name in names} for stage, names in self.stages.items()}

    def unresolved_prerequisites(self, field_name, verified):
        return [name for name in self.prerequisites.get(field_name, ()) if verified.get(name) is not True]


def _rcs():
    import modules.rcs.workflow  # noqa: F401  (owns STATE; tests redirect it)
    from modules.rcs import contract, learning
    from modules.rcs.channel_contract import FIELD_PREREQUISITES, READ_ONLY_FIELDS, RCS_CONTRACT, contract_values
    from modules.rcs.skill import load

    return RegularChannel(
        name='RCS', code='RCS', slug='rcs', fields=contract.FIELDS, route=contract.ROUTE,
        campaign_route=contract.campaign_route, approved_values=contract.approved_values,
        setup_anchor=('campaign_name', 'bot_name'),
        # The shared Preview rule (as WhatsApp and SMS): identity needs the exact campaign name; every other
        # field read at Preview must match, and one the Preview does not display as readable text keeps its
        # independent stage readback, reported as such. Live fa0a8f92: the RCS Preview showed the schedule
        # section's "Send later" and "Time to live:" with no readable value and no schedule/timezone row, while
        # all four had verified at Schedule before Save and Preview was allowed.
        preview_required=('campaign_name',),
        preview_optional=tuple(name for name in contract.FIELDS if name != 'campaign_name') + ('timezone',),
        read_only_fields=READ_ONLY_FIELDS, prerequisites=FIELD_PREREQUISITES,
        summary_labels={'bot_name': ['Bot name', 'Bot']},
        preview_headings=('RCS Campaign Preview', 'RCS Preview'), ttl=True, shortcuts=True,
        state_root=lambda: sys.modules['modules.rcs.workflow'].STATE, learning=learning, contract=RCS_CONTRACT, contract_values=contract_values,
        load_payload=contract.load_payload, approved_digest=contract.APPROVED_DIGEST,
        renewal_from=contract.SCHEDULE_RENEWAL_FROM, load_skill=lambda: load()[0], handoff_command='rcs')


class _Lazy:
    """RCS is the default profile; it is built on first use to avoid import cycles."""

    def __init__(self, factory):
        self._factory = factory
        self._value = None

    def __getattr__(self, name):
        if self._value is None:
            self._value = self._factory()
        return getattr(self._value, name)


RCS = _Lazy(_rcs)
