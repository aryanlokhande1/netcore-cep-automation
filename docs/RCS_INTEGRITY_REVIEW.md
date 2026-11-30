# Focused RCS implementation integrity review

30 November 2026. Engineering review only. No live Netcore execution or provider inference.

## Confirmed defects and corrections

| Location | Finding and correction |
| --- | --- |
| modules/rcs/tools.py, observe | The prior recovery omitted required focus. The call now supplies None and the method has compatible defaults matching ObserveArgs. |
| modules/rcs/skill.py, _project | Snapshot recreation discarded field and approach metadata. Projection now returns verified bytes with the selected version's metadata. |
| modules/rcs/workflow.py, prior_transition | Historical Content receipts can be redacted strings. They are now skipped instead of receiving a dictionary get call. |
| modules/rcs/workflow.py, teacher_packet | The packet omitted permitted proposal categories. It now states whether new failure recovery is eligible, while retaining separately proven successes. |
| modules/rcs/calendar.py, apply | The already-applied schedule branch verified state but left pending set. It now clears pending only after successful verification. |
| modules/rcs/calendar.py, set_time_part | Non-numeric displayed time could raise ValueError at integer conversion. It now returns a named recognition failure. |
| modules/rcs/tools.py, set_field | Calendar entry lacked an explicit independently verified Send later prerequisite. It is now checked before opening the calendar. |

## Execution chain and capability checks

| Boundary or operation | Compatibility evidence |
| --- | --- |
| PowerShell to CLI | PowerShell parser passed. Parameters map to existing flags. Explicit check-only returns before UUID reservation. |
| Configuration to Login | Actual shared startup path accepted configured budgets and credentials and reached the browser constructor. The check stopped at that boundary and blocked network access. |
| Campaign Doer to Deep Agents | Installed AgentMiddleware and create_deep_agent contracts inspected. Actual graph initialized with all six registered RCS Doer tools and the existing permission middleware. |
| MCP to handlers | All six Doer schema dictionaries and the independent Observer schema bind to their handlers. Pydantic supplies documented defaults. No unsupported tool names were added. |
| Internal Python calls | Signature binding check covered 234 direct self-method calls across executor, calendar, Observer, Attempt and completion middleware, including inherited methods. No argument mismatch remained. |
| DOM and accessibility | Browser evaluate and CDP Accessibility.getFullAXTree retain protected-document checks. Accessibility names stay filtered. |
| Screenshots and pointer | Existing privacy masks and stale-image checks remain. Pointer clicks support bound picker openers and GA. Move, hover and wheel use CDP. Pointer clicking arbitrary overlays or Next Step is not advertised. |
| Text, search, selection and keyboard | Existing fill, select_option, click and CDP key operations retained. Real native SDK clicks and selections exercised in local Chromium. Bot keyboard recovery already has historical live evidence. |
| Transitions | Local checks covered fresh binding, popup-only closure, one dispatch and independent destination readback across Setup, Audience, Content and Schedule. Pending/uncertain dispatches remain non-retriable. |
| Schedule and calendar | Local Chromium exercised loading/disabled controls, 2.5-second settling, delayed selected-state observation after one click, calendar open, year, month, day, hour, minute, APPLY and date/time/Summary verification. Calendar identity functions were isolated in the calendar probe. This is not live tenant evidence. |
| Cleanup | Existing shared finally path remains the owner. Local Chromium sessions closed. Historical live reports confirm CLOSED_AND_PROFILE_REMOVED. Interrupted handoffs report unconfirmed cleanup when no receipt exists. |
| Teacher and registry | Sealed latest failure produced analysis-only permissions. Active bytes and lesson metadata match the immutable version. No strategy update or promotion was fabricated. |
| Reporting | Existing per-role provider usage and separate post-cleanup review receipt retained. Assistance is recorded in outcomes and excluded from autonomous graduation. |
| Other checks | Python compilation, imports, PowerShell syntax and git diff --check passed. Existing line-ending warnings are unrelated. |

## Iframe and handoff

Run e5d814ae226b413f895c7ef735e3a5c3 records an IFRAME at x=0, y=0, width=1247, height=100. NEXT STEP occupies x=1042, y=11, width=110, height=35. It was neither in the recognized popup nor in the bound announcement. Center scrolling still encountered this iframe.

The saved evidence contains no source attributes, frame content, dismissal control or keyboard-focus experiment. Application ownership and the exact dismissal action cannot be reconstructed from it. No iframe was removed or bypassed in the runtime.

New read-only diagnostics expose source origin, sandbox, srcdoc and attribute-presence flags, positioning, pointer behavior and a security-title flag without exporting frame contents or URL query strings. The existing operator console supports a single scoped handoff to dismiss an identified ordinary application notification. Refusal, timeout, security-title detection, changed document or changed verified fields stops recovery. The agent rebinds only after independent source verification. This handoff passed local control-flow checks and still needs live validation.

## Independent preparation and remaining limits

Fresh UUID 49870392-ffa0-4a0e-99d6-0949e1fd55be passed check-only and remains unreserved. The exact payload digest is fa4fe9b1a96c2923d403650781298dff717570792169d06070da9083cc54d89f. The approved schedule, 30 November 2026 at 16:00 Asia/Kolkata, was still future at preflight.

An independent retry after the prior stopped Python defect now uses the same linked claim/outcome, sealed-evidence integrity and confirmed-cleanup checks as the retained-uncertainty path. Historical records remain unresolved. This does not retry the original mutation. Ordinary execution and same-name locks retain their checks.

Final live Preview, default TTL validity, real iframe ownership and autonomous repeatability remain unverified. No production skill graduation is claimed. Functional promotion remains conditional on the user's authorized successful autonomous milestone.
