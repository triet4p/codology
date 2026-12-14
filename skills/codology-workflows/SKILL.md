---
name: codology-workflows
description: Choose the Codology workflow for a use case — read-only typed read, read plus Function decision, preview-only, direct invoke with readback/replay, consumer query-to-ref-to-invoke, or approval-gated invoke — with the side-effect boundary of each step stated before anything writes.
---

# Codology Workflows

Pick the workflow by what must be observable at the end, not by which example
happens to be nearby. Every workflow below is a real, runnable path in this
repository; the variant comparison in
[references/variants.md](references/variants.md) maps each one against its
example. The runnable scenario in
[scripts/run_replenishment_journey.py](scripts/run_replenishment_journey.py)
executes the read → decision → preview → invoke → readback → replay journey
end to end and asserts the side-effect boundary at each step.

## Choose by use case

| Use case | Workflow | Real example | Writes? |
| --- | --- | --- | --- |
| Inspect governed data; traverse declared Links; no decision logic | **A. Read-and-traverse** | `examples/governed_read`, `examples/domain_read` | No |
| Compute a proposal from values just read; a human or another system decides later | **B. Read + decide (propose only)** | `examples/replenishment` (`decide`) | No |
| Show exactly what an invoke *would* create, change nothing, consume no request key | **C. Preview only** | `examples/replenishment` (`preview`) | No |
| One trusted host/lab wiring owns authority; create one record and read it back | **D. Direct preview → invoke → readback** | `examples/replenishment` (`order`, `read-order`) | Yes — exactly the previewed writes, once |
| A consumer that must not use SQL or invent grants; opaque ref from a read row feeds the invoke | **E. Consumer query → ref → invoke** | `examples/atomic_approval`, `examples/purchase_order_cli` | Yes — only via the invoked action |
| The decision is not one actor's: approval, rejection, resume, or relayed effects | **F. Approval-gated invoke** | `examples/conditional_approval`, `examples/break_glass_access`, `examples/procurement_finance` | Only after the gate passes; the gated path stays unwritten until then |

Decision shortcuts:

- **Nothing may change on disk** → A, B, or C. Stop there; do not invoke "to
  see what happens".
- **A number must be derived from read values** (for example a shortage
  quantity) → B. The Function call is the decision step; it is not a write.
- **A reviewer must approve the exact payload before it exists** → C first,
  then D or E with the *same* request key and intent.
- **The caller is not the authority holder** → E. Hand the caller a ref
  obtained from an authorized read (`row.as_ref()`); never let the caller
  build refs, grants, or SQL.
- **One person must not be able to complete the action alone** → F. Do not
  collapse the approval into a direct invoke.
- **You only need to prove the model links** → load/link/snapshot only
  (workflow A without a database). Link inspects handlers; it does not run
  them.

## The shared shape

All six workflows share one spine. A step may be omitted only when the use
case does not need it; steps are never reordered or merged silently.

1. **Declare** — `ObjectType` / Link / `Function` / Action declarations with
   pinned DefinitionKeys (identity + version). Pure metadata; no storage
   named here.
2. **Load → link → snapshot** — references resolve, visibility is checked,
   handler contracts are inspected. Still no handler runs and nothing is
   written.
3. **Bind** — `ResourceBinding` / `LinkBinding` map declarations to physical
   tables and columns. Preflight (`check_binding`) proves the file carries
   the claimed schema *without touching it*; a refused binding leaves the
   file unchanged.
4. **Read** — typed query under a read grant; traverse Links by declared
   name. The consumer sees typed values, not rows or SQL.
5. **Decide** (optional) — invoke a declared read-only `Function` on the
   values just read. Output is a proposal in memory/printed text.
6. **Preview** (optional, required before any write you cannot undo) —
   plan the exact invoke with the request key you will commit with. Preview
   writes nothing and does not consume the key; editing inputs and
   previewing again is still the same unstarted attempt.
7. **Invoke** (optional) — the only writing step. Authority and scope are
   re-checked at execution; the handler runs in a guarded transaction.
   Re-sending the same request key with the same intent returns the stored
   result (replay: no second write). Same key with a different intent is
   refused.
8. **Read back** — a fresh authorized read shows the committed state.
   Readback, not the invoke response alone, is the proof. A commit stands
   even when the caller lacks permission to read the result; the result is
   then hidden by the result-read contract, not rolled back.

## Side-effect boundaries (state these before running)

| Step | May create/change | Must never |
| --- | --- | --- |
| Fixture/seed (scenario setup only) | One new database file at an explicit path | Seed, reset, or migrate an existing file |
| Load/link/snapshot | Nothing on disk | Execute a handler |
| Binding preflight | Nothing on disk | Create or alter the target file |
| Read / traverse | Nothing | Write, or expose ungranted definitions |
| Function decision (`decide`) | Nothing on disk; printed proposals only | Create an order/record as a side effect |
| Preview | Nothing on disk; key not consumed | Consume the request key or commit |
| Invoke (`order`) | Exactly the previewed rows, in one guarded transaction, once per key | Write partially, or write twice on replay |
| Readback | Nothing | Be replaced by trusting the invoke return text |

## Runnable scenario

From the repository root, after `uv sync`:

```bash
uv run --locked --no-dev python skills/codology-workflows/scripts/run_replenishment_journey.py
```

Observable outcomes (each asserted by the script; exit 0 only if all hold):

1. Binding preflight passes against the fresh fixture file.
2. `read` shows `product-1` (on hand 3, target 10) traversed to
   `warehouse-1` and `supplier-1`; `product-2` (12 on hand) likewise.
3. `decide` proposes quantity **7** for `product-1` and **0** for
   `product-2`, and `purchase_orders` / `request_ledger` counts stay **0**.
4. `preview --request-key <key>` reports `would_create` /
   `committed: false` for quantity 7, and both counts stay **0** — the key
   is not consumed.
5. `order` with the same key creates exactly one order (quantity 7) and
   prints its id; counts become **1 / 1**.
6. `read-order` reads that same id back with quantity 7.
7. Re-running `order` with the same key and intent prints `replay` with the
   same id, and the counts stay **1 / 1**.

Use `--db <path>` to keep the database for inspection. The script refuses
to run against a path that already exists (existing files are never seeded
over). Without `--db` it uses a temporary file and deletes it afterwards.

To run the shorter read-only variants by hand:

```bash
uv run --locked --no-dev python -m examples.replenishment.fixture --db .tmp/quickstart/replenishment.sqlite
uv run --locked --no-dev python -m examples.replenishment read   --db .tmp/quickstart/replenishment.sqlite
uv run --locked --no-dev python -m examples.replenishment decide --db .tmp/quickstart/replenishment.sqlite
uv run --locked --no-dev python -m examples.replenishment preview --db .tmp/quickstart/replenishment.sqlite --request-key quickstart-order-1
```

## Limits

- The replenishment fixture wiring (`lab` tenant/scope, `lab-reader` /
  `lab-orderer`) is trusted demo wiring owned by the example. It proves the
  journey shape; it is **not** a production host, login, or IAM story.
- Workflows A–D are exercised here against the lab SQLite binding. The named
  read profiles (Postgres/Databricks labs) are read-only surfaces; preview
  and propose are refused on them rather than silently falling back to
  another backend.
- Workflow F examples carry their own gates (approval callbacks, resume,
  relay receipts). Reaching `COMMITTED` is not the same as `DELIVERED`:
  delivery is proven only when the relay receipt validates.
- This skill is standalone: it does not require any other published skill.
  It depends only on the repository examples it names.
