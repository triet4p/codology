# Workflow variants compared against real examples

Each row is a workflow a caller can actually run from this checkout. Columns
that matter for choosing: who holds authority, what the caller may touch,
when (if ever) anything is written, and what proves the outcome.

| | A. Read-and-traverse | B. Read + decide | C. Preview only | D. Direct invoke + readback | E. Consumer query → ref → invoke | F. Approval-gated |
| --- | --- | --- | --- | --- | --- | --- |
| Real example | `examples/governed_read`, `examples/domain_read` | `examples/replenishment decide` | `examples/replenishment preview` | `examples/replenishment order` / `read-order` | `examples/atomic_approval`, `examples/purchase_order_cli` | `examples/conditional_approval`, `examples/break_glass_access`, `examples/procurement_finance` |
| Run it | `uv run python -m examples.governed_read` | `uv run --locked --no-dev python -m examples.replenishment decide --db <file>` | `uv run --locked --no-dev python -m examples.replenishment preview --db <file> --request-key <key>` | `… order --db <file> --request-key <key>` then `read-order --order-id <id>` | `uv run python -m examples.atomic_approval` | `uv run python -m examples.conditional_approval` |
| Caller touches | Typed rows + declared Link traversal only | Typed rows + one read-only Function call | Typed plan of the would-be invoke | The example's lab CLI | Public consumer API: `query`, `row.as_ref()`, `invoke` | Public API plus approval callbacks issued by the engine |
| Authority | Read grants per definition; consumer builds none | Read grants + Function invoke permission | Same authority the later invoke will need | Trusted lab wiring owns tenant/scope/principals (`lab-reader`, `lab-orderer`) | Host-issued session/grants; ref comes from an authorized row, never hand-built | Per-actor principals; approver ≠ requester where the gate says so |
| Writes before invoke | None | None | None | None (fixture file creation aside) | None | None; gated path also writes no business row and no outbox until approved |
| The writing step | — | — | — | `order`: one guarded transaction | `invoke`: action handler in a guarded transaction | `resume` after an approving callback; effects relay separately |
| Proof of outcome | Returned typed values / traversals | Printed proposals (7 / 0 in replenishment) | `would_create`, `committed: false`, exact `creates` payload | `read-order` by id + table counts; replay returns stored result | `COMMITTED` with one transaction id, replay `deduplicated`, reconcile on a fresh connection | `AWAITING_APPROVAL` before the gate; committed rows + outbox after; `DELIVERED` only on a validated relay receipt |
| Side-effect boundary | Read-only by construction | Proposal is text/memory only — no order exists because decide ran | Key not consumed; edit input and preview again freely | Same key + same intent = replay (no second write); same key + different intent refused | Denied read/invoke leaves no partial writes; split binding and mid-transaction failure roll back | Wrong-authority callback is `DENIED` and changes nothing; rejection writes no business effect |

## How the variants differ in practice

- **A vs B.** A answers "what is linked to what" (multi-hop traversal, ref /
  resolve, the same consumer over two domains in `domain_read`). B adds
  exactly one thing: a declared Function evaluated on the values A read.
  If the output must influence a later write, it is still only a proposal
  until an invoke consumes it.
- **B vs C.** B decides *how much*; C decides *exactly what would be
  written*. Preview C reuses the decision inputs (product/warehouse/
  supplier refs + quantity 7) and renders them as the planned create, so a
  reviewer approves the payload, not an intention.
- **C vs D.** C is D with the commit step withheld. The request key is
  chosen at preview time and deliberately not claimed, which is what makes
  "preview, adjust, preview again, invoke once" safe. D's lab wiring is
  the simplest possible host: convenient for learning, never to be mistaken
  for real tenancy or IAM.
- **D vs E.** In D the example's own wiring supplies authority, so the
  caller rides on lab grants. In E the consumer is a separate party: it
  queries, takes `VersionedRef` from the row, and invokes; the host checks
  session, grants, and result-read rights distinctly. Choose E whenever
  "the code that asks" and "the party allowed to act" are different
  principals — which is the production-shaped case.
- **E vs F.** E's invoke is attributable to one actor and commits at once.
  F inserts a policy gate between invoke and effect: the engine issues the
  callback key/fingerprint, an authorized approver answers, and only then
  does `resume` commit. Break-glass shows the threshold form (duration or
  sensitivity) and the multi-domain ownership form; conditional approval
  shows the ordinary approve/reject/resume/relay form. Skipping F and
  calling the action directly is not an optimization — it removes the gate
  the use case exists for.

## Choosing, concretely

- Dashboard, audit view, migration check, link inspection → **A**.
- Reorder suggestion, pricing hint, eligibility computation shown to a
  human/another system → **B**.
- Confirmation screen, dry-run, pre-commit review artifact → **C**.
- Internal lab/demo script where one trusted process owns everything →
  **D** (and keep the `lab` wiring inside the fixture boundary).
- Service/CLI acting for a named principal against someone else's store →
  **E**.
- Four-eyes approval, break-glass access, durable pending work → **F**.

## Non-claims carried by every variant

- Lab profiles and fixtures are governed demos on recorded profiles, not a
  hosted model choosing tools, and not a public transport or wire format.
- A committed invoke is not a delivered effect; relay receipt is a
  separate proof (workflow F, and the composed path in the replenishment
  quickstart).
- Denied result-read hides the result; it does not undo the commit.
- No variant seeds, resets, or migrates an existing database file.
