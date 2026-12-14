# Trace: replenishment shortage quantity (declaration → link → read → Function gate → handler)

One real-code path through the replenishment example. Every citation is
`path:line` + symbol, verified against the source tree by
`scripts/verify_trace.py`. The point of the trace is the static/runtime
split: stages 1–4 inspect and pin; only stage 6 executes the handler.

## Stage 1 — Declaration (pure metadata, nothing runs)

`examples/replenishment/model.py`:

- `:113` — `def shortage_quantity(stock: int, target_stock: int) -> int:` —
  the plain helper holding the rule: `max(0, target_stock - stock)` (`:120`).
- `:123` — `class ReplenishmentQuantity(Function):` — the behavioral
  declaration.
- `:126-131` — `identity`/`version` (from
  `REPLENISHMENT_QUANTITY`, `:45`), `permission`
  (`REPLENISHMENT_QUANTITY_PERMISSION`, `:46`:
  `replenishment.replenishment_quantity.invoke`), declared parameters
  `on_hand: int`, `target_stock: int`, and `result = int`.
- `:133` — `def handler(self, ctx: FunctionContext, on_hand: int, target_stock: int) -> int:`
  whose body (`:134`) is `return shortage_quantity(on_hand, target_stock)`.
- `:151` — `class Replenishment(Module):` with `exports` including
  `ReplenishmentQuantity`; `:167` `DEFINITIONS` and `:176`
  `REPLENISHMENT_GROUP = ModuleDeclarations(Replenishment, DEFINITIONS)`
  assemble the load input.

Reading this stage tells you the contract (inputs, result, permission name)
and where the rule lives. It executes nothing: a class body only defines
`handler`.

## Stage 2 — Load (collect and validate fields)

`examples/replenishment/model.py:190` — `load_model()` returns
`load(REPLENISHMENT_GROUP)`.

`src/codology/model/loading.py:140` — `def load(*groups: ModuleDeclarations) -> LoadedDeclarations:`
collects the groups, enforces one owner per definition and unique
identities, and validates declaration fields. The module docstring
(`loading.py:4-6`) bounds the stage: load "does not resolve references,
check exports, call a handler, or touch a backend."

## Stage 3 — Link (resolve references; inspect the handler, never call it)

`examples/replenishment/model.py:195` — `link_model()` returns
`link(load_model())`.

`src/codology/model/linking.py`:

- `:10` — docstring: handlers "are inspected, never called, and dependencies
  are read only from declarations."
- `:125` — `def link(loaded: LoadedDeclarations) -> LinkedDeclarations:`
  resolves references, export visibility, and kinds.
- `:309` — `def _check_handler(` — the handler-contract check for
  `Action`/`Function` declarations.
- `:320` — `signature = handler_signature(declaration)` — obtains the
  handler signature for comparison only.
- `:332` — `actual = tuple(parameter.name for parameter in tuple(signature.parameters.values())[2:])`
  — drops `self, ctx` and compares the remaining names, in order, with the
  declared properties (`on_hand`, `target_stock`); annotations are then
  checked against the declared contract (`:340-360`).

`src/codology/declarations/handler.py`:

- `:21` — `def handler_signature(cls: type[object]) -> inspect.Signature:`
- `:43` — `signature = inspect.signature(raw)` — the actual inspection.
  `inspect.signature` reads the function object; it does not invoke it.

**Static-link verdict:** after `link_model()`, the handler's *shape* is
proven compatible with the declaration. The handler body has not run — stage
3 contains no call to `handler(...)`. The verification script proves this
behaviorally by counting `shortage_quantity` calls across load/link (see
"Proof" below).

## Stage 4 — Snapshot and bind (pin the exact revision; still no execution)

`examples/replenishment/model.py:200` — `build_snapshot()` returns
`snapshot(link_model())`; `src/codology/model/snapshot.py:188` —
`def snapshot(linked: LinkedDeclarations) -> Snapshot:` publishes the
immutable model.

The caller in `examples/replenishment/decision.py` then pins the Function:

- `:78` — `linked = link_model()`
- `:79` — `published = snapshot(linked)`
- `:80` — `bound = bind_function(published, REPLENISHMENT_QUANTITY)`

`src/codology/actions/function_call.py:145` — `def bind_function(published: Snapshot, function: DefinitionKey) -> BoundFunction:`
looks up the exact `(identity, version)` in the snapshot and refuses a
missing/private revision; it binds the declared permission string to the
call. Still no handler execution — binding is a static pin.

## Stage 5 — Read branch (typed values arrive through the host/adapter binding)

The Function consumes already-read values; reading is a separate branch with
its own boundary:

- `examples/replenishment/decision.py:139` — `decide_wiring` returns
  `decide_inventory(read_inventory_from_wiring(wiring))`.
- `examples/replenishment/read.py:83` — `def read_inventory_from_wiring(`;
  `:98` iterates `wiring.read_products().rows` and traverses the product's
  warehouse/supplier links into `ProductReport` values
  (`on_hand`, `target_stock`, …).
- `examples/replenishment/binding.py:507` — `def bind(database: Path) -> FixtureWiring:`
  preflights one exact SQLite file and assembles demo-local authority:
  a `Principal` with per-definition read permissions and `ReadGrant`s
  (`:522`), plus the adapter instance
  `:536` — `provider=SQLiteProvider(database, SESSION, BINDINGS)`.

Boundary statement: the declaration names the data; the binding (host-side
wiring in the example) owns the principal, grants, and provider. Changing
the physical mapping changes only this stage — the `ProductReport` values
and the Function call are unchanged.

## Stage 6 — Function gate (permission first, then the single execution site)

`examples/replenishment/decision.py`:

- `:87` — `principal = Principal(` carrying
  `frozenset({REPLENISHMENT_QUANTITY_PERMISSION})` — the demo-local grant
  the caller holds (the declaration only named it at stage 1).
- `:94` — `result = call_function(` with the typed `on_hand`/`target_stock`
  parameters from each `ProductReport`.

`src/codology/actions/function_call.py`:

- `:489` — `def call_function(` — the public gate; `:391` —
  `def _call_function_core(` does the work.
- `:435` — `if bound.permission not in principal.permissions:` raises
  `FunctionCallDenied` — authority is decided **before** any handler code.
- `:453` — arguments are validated against the bound contract
  (`_validate_arguments`, `:565`).
- `:467` — `value = handler(declaration(), ctx, **arguments)` — the **only**
  execution site on this path. Here, and only here, the stage-1 handler body
  runs: `shortage_quantity(on_hand, target_stock)`.
- The returned `value` is validated against the declared `result` contract
  before `FunctionResult` is released (`:479` onward).

So for a product with `on_hand=3`, `target_stock=10`, the quantity is `7`;
for `on_hand=12`, `target_stock=10`, it is `0` (`max(0, 10 - 12)`) — the
values the example's `decide` command prints.

## Static link vs handler execution — the distinction this trace proves

| | Static link (stages 2–4) | Handler execution (stage 6) |
|---|---|---|
| Entry points | `load` (`loading.py:140`), `link` (`linking.py:125`), `snapshot` (`snapshot.py:188`), `bind_function` (`function_call.py:145`) | `call_function` (`function_call.py:489`) → `_call_function_core` (`:391`) |
| Handler contact | `handler_signature` → `inspect.signature(raw)` (`handler.py:43`); parameter names/annotations compared (`linking.py:320`, `:332`) | One call: `handler(declaration(), ctx, **arguments)` (`function_call.py:467`) |
| Authority needed | None — pure functions of the declarations | A principal holding the declared permission (`function_call.py:435`) |
| Observable effect of stage | A checked, pinned model revision | A validated result value + provenance; the rule (`shortage_quantity`) actually computed |

Saying "linking ran the handler" collapses the two columns. The correct
sentence for this trace: *linking verified that `ReplenishmentQuantity.handler`
(`model.py:133`) matches the declared contract, and the Function gate later
executed it at `function_call.py:467` under the caller's permission.*

## Proof

From the repository root:

```bash
uv run --locked --no-dev python skills/codology-code/scripts/verify_trace.py
```

The script (1) checks that every `path:line` cited above still contains the
expected symbol text, (2) wraps `shortage_quantity` with a counter and shows
load/link/snapshot/bind leave the counter at 0, and (3) calls
`decide_inventory` with two typed products and shows the counter rises only
then, with quantities 7 and 0. Exit 0 with a final `PASS` line means the
trace matches the code as checked out.
