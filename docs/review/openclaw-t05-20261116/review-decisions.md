# One independent final review and one fix pass

Reviewer: gpt-6-astra, fresh read-only context, a167ae5 versus f875caa. Verdict: not ready to deploy. No re-review will be requested.

Sorted findings accepted for the single TDD fix pass:

| ID | Grade by user effect | Required behavior |
|---|---|---|
| F01 | Critical | Root deployment configuration loaded before singleton; implicit mission source and recovery CLI require PostgreSQL; no old SQLite fallback. |
| F02 | Critical | Agent evidence belongs to declared Agent; reject supplied unknown step/Agent without silently widening scope. |
| F03 | Critical | EMFILE/EIO/ESTALE and inspection failures are temporary; confirmed binding invalidity is permanent; lifecycle/outboxes reflect that distinction. |
| F04 | Critical | Compare current canonical revision/authority under write transaction before source withdrawal; stale proof cannot archive a new manual edit. |
| F05 | Critical | Project-limited profile material is project scoped in every projection consumer; retain a true global preference control. |
| F06 | Important | Malformed optional extraction cannot block accepted delivery; diagnostics distinguish malformed/absent from deliberate empty. |
| F07 | Important | Fair reconciliation, terminal/manual-attention reporting and temporary-source retries beyond normal attempt budget. |
| F08 | Important | An unsuccessful attempt cannot consume the final successful delivery intent on the same plan. |
| F09 | Important | Distinct stable compensating graph event ID; real bridge status verification and durable reactivation after temporary outage. |
| F10 | Important | Graph/vector items require canonical reviewed authority and current display title; independently authorized direct facts retain normal channel. |
| F11 | Important | Approval pins a legacy pending candidate's current proof; serving rejects unpinned/corrupt proofs; malformed stored refs degrade one item. |
| F12 | Important | Scoped profile publication never supersedes a global fact or another project's fact; reuse project canonical representation. |
| F13 | Important | Selected unrecorded mission is manual-review-only; CLI mission filter never drains unrelated work; exit status reflects failure. |
| F14 | Important | Direct profile/saved-pack reads distinguish current eligibility from immutable historical evidence, before any new search. |
| F15 | Important (regraded from Minor) | The real graph client uses a 4,000-character excerpt. Valid long reviewed memories must not disappear solely because the verifier assumes 8,000. This is a functional omission to repair with F10. |

Minor deferred: filter event projection queries/cache source reads per validation phase for efficiency. Correctness and final independent recheck remain required; optimize with measured T08 latency rather than weakening admission.

Declined-to-judge rulings (executor):

- Final: Ruling: T02 native pagination/schema/export unchanged — outside this implementation and covered by prior acceptance; no new native history claim — cost if wrong: a separate T02 regression could be missed, so retain inherited regression suite.
- Final: Ruling: T01/T03 discovery and native rule refresh unchanged — retain their owners; T05 binding failure classification is in the fix pass — cost if wrong: stale rule behavior would require a separate approved rule change.
- Final: Ruling: T04 business receipt/retry mechanics unchanged — only extraction-intent interaction with existing same-plan retry is fixed here — cost if wrong: business execution dedupe remains dependent on T04 checks, included in focused regression.
- Final: Ruling: T08/T09 semantic effectiveness and rollout remain proposed — scope/provenance is fixed; quality benefit is not claimed — cost if wrong: a verified source can still be unhelpful, requiring the scheduled quality gate.
- Final: Ruling: existing finance cold-install migration failure, exact nine baseline failures and T06–T11 remain separate — no unsolicited broad fixes or false full-green claim — cost if wrong: the retained issues remain unresolved and explicitly disclosed.
- Final: Ruling: historical no-intent recovery remains manual — never recreate a model/business decision; explicit CLI handling is fixed — cost if wrong: an old extraction opportunity requires a human to re-propose verified knowledge.
- Final: Ruling: semantic truth of free-text failure lessons remains administrator-owned — bind real failed steps and evidence; do not auto-publish or label failure as success — cost if wrong: human review may still approve an incorrect interpretation.
