# Architecture decisions

- Phase 1 migrates persistent state and records the target. Phase 2 implements it. Phase 3 supplies live SMS evidence under separate authorization.
- Preserve the existing browser stack, trusted Login, and approved WhatsApp execution behavior. Reuse the existing graph and version registry when consolidating SMS execution.
- LangGraph automatically conducts up to three authorized iterations and owns orchestration, authorization, lifecycle and failure routing. A single continuous Campaign Doer per iteration owns all normal navigation and interactions through MCP. Observer verifies independently.
- Require fresh owned headed Chromium, the Login Doer, and human Login and tenant confirmation every iteration. The supervised pathway works without `NETCORE_EVIDENCE_FILE`. Record the checkpoint as `OPERATOR_CONFIRMED`. Report independent authentication only when the separate verification capability establishes it.
- Applicable payload authorization bounds progress through verified Preview. No coaching or individual stage approvals are required afterward within that scope. Save & Publish, Activate and Send stay prohibited. Existing separately authorized draft operations retain their current safeguards. Prior possible persistence requires reconciliation before a new write.
- Supervised SMS has no name-availability gate for a new creation attempt. Operator confirmation of Login and payload authorization precede the continuous Campaign Doer. An explicit Netcore duplicate-name rejection stops the attempt. Durable claims distinguish proven picker preparation, field events with unverified persistence, and persistence-capable transitions. Prior unsettled claims stop before Login or automated lookup. Settled prior claims still require independent absence evidence. WhatsApp retains its existing reconciliation policies.
- Teacher automatically updates the channel's working `strategy.md` with validated, evidence-backed recovery guidance. Failed actions can support a hypothesis and prior successful execution is unnecessary to test it. Guidance-only updates require no additional human approval and cannot affect payloads, permissions or security boundaries. Stable `SKILL.md` promotion remains separate.
- Each subsequent Doer automatically loads the latest validated working strategy and records the exact bytes and hash. Preserve evidence lineage and rollback. Keep bounded Doer and Teacher budgets independent. Doer cannot consume Teacher's reserved diagnostic capacity.
- Store private safety state outside rotatable outputs. Historical reports, dependency maps, prompts and test results are evidence tied to their original code and scope. This decision record, the architecture and implementation status supersede conflicting historical instructions.


## RCS campaign, 29 November 2026

- Apply the operator-approved RCS scope from confirmed Login through independently verified Preview. Save and Preview is the final authorized persistence action. Separate live and inference authorization and one unused attempt UUID per accepted test draft govern execution.
- Use the regular headed browser profile. Preserve the stronger supervised Login checks and the existing independent verification capability.
- Use the exact approved payload digest, and check schedule eligibility at preparation, iteration start, campaign entry and final progression. Preserve the application TTL. If its validity cannot be established, stop before Save and Preview.
- Retain per-attempt persistence claims, evidence, and verified outcome receipts. A same-name lock prevents concurrent runs. An explicitly authorized independent RCS test draft may use a fresh UUID while a prior uncertain-write claim remains unresolved, provided the exact payload grant, linked claim and outcome, sealed evidence integrity, and confirmed prior cleanup are established. The reservation records the preserved historical claim and outcome hashes. Ordinary execution still requires reconciliation. Each independent execution starts a fresh campaign creation session.

## P0 supervised SMS learning

- The owned attempt closes before Teacher analysis. Preserve captured evidence and apply new strategy bytes in a fresh authorized execution.
- Reserve independent Teacher capacity for structured diagnosis and bounded corrections. Return validation errors and aliases to Teacher for revision. Keep citations and proposed procedures subject to the original validation.
- Tie graduation to the exact strategy and approved payload across three distinct eligible live runs. Stable promotion requires explicit approval. Preserve prior stable and working versions in the existing private SMS namespace.
