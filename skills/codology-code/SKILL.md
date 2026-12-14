---
name: codology-code
description: Trace and explain Codology library code end to end — from a declaration through load/link to a read, a Function call, or an Action, into the host/adapter boundary — without confusing static linking (which inspects handlers) with handler execution. Use when asked how something works in the Codology codebase, where a behavior lives, what runs when, or to cite the exact file/symbol responsible for a step.
---

# Codology Code Explanation

Standalone skill: everything needed is in this directory plus a Codology
source checkout. It does not require any sibling skill.

This skill teaches one route through the library:

```text
declaration ──load──> collected model ──link──> checked model ──snapshot──>
  ├─ read branch:   binding (host wiring) ──> provider/adapter ──> typed rows
  ├─ Function branch: call gate ──> handler(declaration(), ctx, **arguments)
  └─ Action branch:  engine invoke ──> handler in a scoped unit of work
host boundary (all branches): session / grant / tenant authority lives in
codology.host.*, outside the portable package.
```

## The one rule that prevents most wrong explanations

**Link inspects handlers; it never calls them.** `load` collects and checks
identity/fields, `link` resolves references and compares the handler's
*signature* against the declared contract, and `snapshot` publishes the
result. A handler body runs only later, at an explicit execution site
(`call_function` for Functions, the engine for Actions). Never write "the
handler runs during linking" — cite the inspection site and the execution
site as two different lines.

## When to activate

Activate when the task is any of:

- explaining how a Codology behavior flows from declaration to effect;
- locating which module owns a step (declaration, load, link, read, call
  gate, engine, host, adapter);
- answering "what runs, when, and under whose authority?" for a symbol;
- producing a trace with file/symbol citations a reader can re-check.

Do not use it to *use* the public API (that is API usage, not code tracing),
to operate host IAM/approval flows, or to claim backend parity. This skill
reads code; it does not change authority boundaries.

## Procedure

### 1. Start at the declaration

Find the declaring class and read its contract before following any call:

- identity/version strings — lookup is by the exact `(identity, version)`
  pair, never by class or file name;
- declared parameters/fields and `result` (for `Function`);
- the `permission` string for behavioral declarations — this names a
  *contract*, not a grant the caller holds;
- the `handler(self, ctx, ...)` definition — note its line, but do not yet
  claim it runs.

Read points: the module that defines the declaration (e.g.
`examples/replenishment/model.py` in the worked trace,
`src/codology/declarations/` for the declaration kinds themselves).

### 2. Load — collect, do not resolve

`load()` in `src/codology/model/loading.py` collects explicit
`ModuleDeclarations` groups, enforces one owner per definition and unique
(non-anonymous) identities, and validates declaration fields. It does not
resolve references, check exports, call a handler, or touch a backend
(module docstring, `loading.py:4-6`).

### 3. Link — resolve and inspect, never execute

`link()` in `src/codology/model/linking.py` resolves references, visibility
across module exports, and kinds. For `Action`/`Function` declarations,
`_check_handler` (`linking.py:309`) calls `handler_signature`
(`src/codology/declarations/handler.py:21`), which returns
`inspect.signature(raw)` (`handler.py:43`); link then compares the handler
parameter names after `self, ctx` with the declared properties
(`linking.py:332`) and checks parameter annotations against the declared
contract. The module docstring states the boundary directly: handlers "are
inspected, never called" (`linking.py:10`).

When explaining this stage, say *what was compared* (signature, names,
annotations, references, exports) — not what the handler computes.

### 4. Snapshot and bind — pin the exact revision

`snapshot()` (`src/codology/model/snapshot.py:188`) publishes the linked
model as an immutable snapshot. Binding then pins one exact revision:
`bind_function` (`src/codology/actions/function_call.py:145`) refuses a
missing, private, or differently-versioned Function instead of falling back.
Nothing at this stage executes a handler either.

### 5. Follow exactly one execution branch

**Read branch.** Values come from a host-assembled binding: a principal, a
`ReadGrant` set, a bound link graph, and a provider (adapter) instance. In
the worked trace: `bind()` builds `FixtureWiring` with
`provider=SQLiteProvider(...)` (`examples/replenishment/binding.py:536`),
and `read_inventory_from_wiring` reads typed rows through it
(`examples/replenishment/read.py:83`). Host-issued governed reads live in
`src/codology/host/read/governed_read.py` (`GovernedReader`, line 217);
portable read contracts live in `src/codology/read/`. The declaration itself
opens no connection.

**Function branch.** `call_function`
(`src/codology/actions/function_call.py:489`) delegates to
`_call_function_core` (line 391). The permission check
`bound.permission not in principal.permissions` (line 435) refuses the call
*before* the single execution site
`handler(declaration(), ctx, **arguments)` (line 467). Cite both lines: the
gate is the authority story, line 467 is the only place the handler runs.

**Action branch.** `invoke` in `src/codology/actions/engine.py` (line 382)
validates authority/scope and executes the handler inside a scoped unit of
work (execution site `handler(declaration(), ctx, **arguments)`, line 378),
then commits a guarded transaction. Host-side, `HostInvokeToolset.dispatch`
in `src/codology/host/invoke.py` (line 203) checks session and grants before
asking the engine to invoke.

### 6. Name the host/adapter boundary explicitly

For every trace, end by stating who owns what across the boundary:

| Side | Owns |
|---|---|
| Portable package (`codology` root, `declarations`, `model`, `read`, `actions` ports) | Declaration contracts, static load/link, snapshot, call/engine gates |
| Host (`codology.host.*`) | Sessions, tenants, grants, credentials, policy, approvals — checked before invocation and separately for result access |
| Adapter (in-wheel `codology.adapters.*` or external `adapter_packages/`) | Provider connection and storage mapping behind a binding; never declaration logic |

Importing `codology` must not require a database or backend SDK; if a trace
seems to cross from a declaration straight to a connection, a binding or
host wiring step has been skipped — go back and find it.

## Call boundaries — what to state at each crossing

| Boundary | Checked before crossing | Runs after crossing |
|---|---|---|
| load → link | Identities unique, fields valid | Reference/export/kind resolution; handler signature inspection |
| link → snapshot | References and handler contracts match declarations | Immutable publication; exact-revision binding |
| caller → Function gate (`call_function`) | Snapshot kind/exported, permission in principal, arguments validate | Handler execution (one site), result validation, provenance |
| host → engine (`invoke`) | Session, root/child claims, read grants at current scope | Handler in scoped unit of work; guarded commit |
| binding → provider | Preflight of the exact file/profile; grants per definition | Typed query/link traversal over stored rows |

## How to cite file/symbol

- Cite `path:line` plus the symbol name, e.g.
  `` `ReplenishmentQuantity.handler` — `examples/replenishment/model.py:133` ``.
- Cite the declaration line, the link/inspection line, and the execution
  line **separately**; never let one citation do two jobs.
- Prefer the narrowest line that proves the claim: the `inspect.signature`
  call proves inspection; the `handler(declaration(), ...)` call proves
  execution; the permission comparison proves the gate order.
- Quote docstring boundary sentences when they exist (e.g. "Handlers are
  inspected, never called") instead of paraphrasing them into weaker claims.
- If a step is not in the code you read, say so — do not fill the gap with a
  plausible module name.

## Common confusions to avoid

- "Linked, therefore executed" — link compared the signature; execution
  needs a call gate/engine invocation with a principal.
- Permission string in a declaration read as a held grant — the caller must
  present it; the gate at `function_call.py:435` is where that is decided.
- Identity inferred from class/file names — identity is the declared string.
- Snapshot `lookup` treated as execution — lookup only finds the pinned
  entry; it runs nothing.
- Host authority described as part of the declaration — grants/sessions are
  host-owned and checked outside the portable boundary.

## Worked trace and verification

- [references/trace-replenishment-function.md](references/trace-replenishment-function.md)
  — one real-code trace: `ReplenishmentQuantity` declaration → load/link →
  typed read via the SQLite binding → `call_function` gate → handler.
- Run the proof script from the repository root:

```bash
uv run --locked --no-dev python skills/codology-code/scripts/verify_trace.py
```

Expected: every cited line contains the expected symbol text (`PASS line`),
the handler counter stays at 0 through load/link/snapshot, then rises only
when the Function is actually called through the gate, ending with `PASS`
(exit 0).

## Boundaries and limits

- This skill explains the current source checkout; line citations are pinned
  to the tree the trace was verified against and must be re-checked after
  code moves.
- It covers the portable pipeline plus the host/adapter boundary as
  documented in `AGENTS.md` and `docs/dev/source-layout.md`; it does not
  replace backend connection runbooks or host operations.
- Examples and this skill directory are repository content, not wheel
  content; the library never imports either.
