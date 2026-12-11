"""Stage-scoped Doer guidance: the part of the validated working strategy and of the layered knowledge that
applies to the Doer's current stage, swapped into the system message in place of the full strategy text.

The stored strategy, its version and its digest are unchanged; the Doer receives a deterministic projection of
the same validated document. Each stage view is rendered once, recorded with its exact bytes and digest (and the
knowledge entry ids and base/overlay digests it drew on), and stays byte-identical for every request of that
stage, so the provider's prompt-prefix cache is invalidated only at a stage change.

Shared by the SMS runtime and the shared RCS/WhatsApp runtime; it adds no browser behavior.
"""

import hashlib

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import SystemMessage

KNOWLEDGE_LIMIT = 6


def _sha(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


class StageGuidance(AgentMiddleware):
    """``full_text`` is the exact strategy text the system prompt was built with. ``stage_of`` returns the
    current campaign stage. ``learning`` is the channel's binding of the shared engine."""

    def __init__(self, *, strategy, learning, slug, stage_of, trace, directory=None, knowledge_store=None,
                 stage_fields=None):
        self.full_text = strategy.content
        self.strategy = strategy
        self.learning = learning
        self.slug = slug
        self.stage_of = stage_of
        self.trace = trace
        self.directory = directory
        self.stage_fields = stage_fields or {}
        self.views = {}
        self.unapplied_reported = False
        self.document, self.statuses = None, None
        try:
            self.document, self.statuses = learning.strategy_document(strategy)
        except (ValueError, OSError, KeyError) as error:
            # A strategy whose structured source cannot be re-read keeps the full text: never less guidance.
            self.document_error = getattr(error, 'code', None) or str(error) or type(error).__name__
        else:
            self.document_error = None
        self.store = knowledge_store
        if self.store is None:
            try:
                from learning import knowledge

                self.store = knowledge.load_store()
            except Exception as error:  # knowledge is advisory: its absence never blocks the Doer
                self.knowledge_error = getattr(error, 'code', None) or type(error).__name__
            else:
                self.knowledge_error = None
        else:
            self.knowledge_error = None

    def view(self, stage):
        if self.document is None:
            return None
        if stage not in self.document['stage_notes']:
            stage = 'setup'  # before the campaign form opens (entry), the next work is Setup
        if stage in self.views:
            return self.views[stage]
        text = self.learning.stage_view(self.document, version=self.strategy.metadata['version'],
                                        digest=self.strategy.digest, stage=stage, statuses=self.statuses)
        entries = []
        if self.store is not None:
            from learning import knowledge

            entries = knowledge.retrieve(self.store, channel=self.slug, stage=stage,
                                         fields=self.stage_fields.get(stage, ()), audience='doer',
                                         limit=KNOWLEDGE_LIMIT)
            rendered = knowledge.render_for_doer(entries, self.slug)
            if rendered:
                text += '\n' + rendered + '\n'
        record = {'stage': stage, 'text': text, 'sha256': _sha(text), 'bytes': len(text.encode('utf-8')),
                  'knowledge_ids': [entry['id'] for entry in entries]}
        self.views[stage] = record
        file = None
        if self.directory is not None:
            file = f'loaded-strategy-{stage}.md'
            try:
                (self.directory / file).write_bytes(text.encode('utf-8'))
            except OSError:
                file = None
        self.trace.agent_event(f'{self.slug}_doer_stage_guidance', role='doer', stage=stage,
                               strategy_version=self.strategy.metadata['version'],
                               strategy_sha256=self.strategy.digest, view_sha256=record['sha256'],
                               view_bytes=record['bytes'], full_strategy_bytes=len(self.full_text.encode('utf-8')),
                               knowledge_ids=record['knowledge_ids'],
                               knowledge=self.store.provenance() if self.store is not None else None,
                               knowledge_unavailable=self.knowledge_error, file=file)
        return record

    def _report_unapplied(self, reason):
        if not self.unapplied_reported:
            self.unapplied_reported = True
            self.trace.agent_event(f'{self.slug}_doer_stage_guidance', role='doer', status='FULL_STRATEGY_SUPPLIED',
                                   reason=reason, strategy_sha256=self.strategy.digest)

    def scoped(self, request):
        record = self.view(self.stage_of())
        if record is None:
            self._report_unapplied(self.document_error or 'STAGE_VIEW_UNAVAILABLE')
            return request
        message = request.system_message
        content = message.content if message is not None else None
        if isinstance(content, str) and self.full_text in content:
            return request.override(system_message=SystemMessage(content=content.replace(self.full_text, record['text'], 1)))
        if isinstance(content, list):
            blocks, done = [], False
            for block in content:
                text = block.get('text') if isinstance(block, dict) else block if isinstance(block, str) else None
                if not done and text and self.full_text in text:
                    text = text.replace(self.full_text, record['text'], 1)
                    block = {**block, 'text': text} if isinstance(block, dict) else text
                    done = True
                blocks.append(block)
            if done:
                return request.override(system_message=SystemMessage(content=blocks))
        self._report_unapplied('STRATEGY_TEXT_NOT_IN_SYSTEM_MESSAGE')
        return request

    async def awrap_model_call(self, request, handler):
        return await handler(self.scoped(request))


# ----- cache-friendly history -----------------------------------------------------------------------------------

def history_window(messages, *, keep, block):
    """The Doer's retained tool exchanges since the latest user instruction, with a block-stable start.

    A sliding window of the last ``keep + 1`` exchanges moves its start on every request, so no part of the history
    is ever a reusable provider prompt prefix. Here the start moves only in steps of ``block`` exchanges: between
    ``keep`` and ``keep + block - 1`` exchanges are retained (never fewer than before), and every request inside one
    block repeats the previous request's messages byte for byte before appending the new exchange. Assistant
    reasoning text is dropped (it is not browser evidence); tool calls and results are kept in pairs.

    Returns (human message or None, retained messages, index of the first retained exchange)."""
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

    human = next((message for message in reversed(messages) if isinstance(message, HumanMessage)), None)
    start = max((index for index, message in enumerate(messages) if message is human), default=-1)
    calls = [index for index in range(start + 1, len(messages))
             if isinstance(messages[index], AIMessage) and messages[index].tool_calls]
    first = 0 if len(calls) <= keep else ((len(calls) - keep) // block) * block
    window = messages[calls[first]:] if calls else messages[start + 1:]
    paired = [message.model_copy(update={'content': '', 'additional_kwargs': {}, 'response_metadata': {}})
              if isinstance(message, AIMessage) else message
              for message in window if isinstance(message, ToolMessage)
              or isinstance(message, AIMessage) and message.tool_calls]
    return human, paired, first
