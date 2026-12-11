"""Composed login guidance; submission readiness is shared with standalone login."""
from langchain.agents.middleware import hook_config

from deep_agents.live_tools import LiveBrowserTools, LoginCompletionGate


class SupervisedLoginCompletionGate(LoginCompletionGate):
    @hook_config(can_jump_to=['end'])
    async def abefore_model(self, state, runtime):
        self.login_tools.require_launch_authorization()
        if self.login_tools.supervised_submission_completed():
            browser = self.login_tools.browser
            event = ('login_doer_yielded_for_verification' if getattr(browser, 'launch_grant', None) is not None
                     else 'login_doer_yielded_for_confirmation')
            browser.trace.agent_event(event, role='controller')
            return {'jump_to': 'end'}
        return None


class HandoffLoginTools(LiveBrowserTools):
    supervised_confirmation = False

    def require_launch_authorization(self):
        grant = getattr(self.browser, 'launch_grant', None)
        if grant is not None:
            grant.require_unexpired()

    async def submit(self, account_reference, username_reference, password_reference, submit_reference):
        self.require_launch_authorization()
        return await super().submit(account_reference, username_reference, password_reference, submit_reference)

    def completion_middleware(self):
        if self.supervised_confirmation:
            return SupervisedLoginCompletionGate(self)
        return super().completion_middleware()

    def supervised_submission_completed(self):
        return (self.browser.login_submissions == 1 and not self.terminal_error
                and any(f['kind'] == 'SUBMITTED_ONCE' for f in self.browser.trace.step_facts))

    handoff_instructions='\nComposed workflow login handoff: a normal recognized credential form has\ncredential_form=true and may be labeled HUMAN_ACTION_REQUIRED by the independent\nlogin verifier. Without a challenge, rejection, expired/restricted state or guard\nfailure this is the authorized submit_login action state, not wrong_context.\nUse its four inspected opaque references and the existing trusted broker exactly once.\nNever retry a consumed submission. An existing session can finish without submission\nonly when current independent verification establishes AUTHENTICATED_AND_VERIFIED.\nMissing independent evidence after one completed submission stays unverified and may\nbe offered to the separate human POC checkpoint. Never claim authentication yourself.\n'
