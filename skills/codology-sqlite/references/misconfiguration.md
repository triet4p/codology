# SQLite misconfiguration symptoms — `--db` route

Recognise first, fix second. The exit code tells you which layer refused;
the message tells you why. Two rules prevent most wrong fixes:

- **Exit 2** = path/selection refusal (argparse or the CLI's own
  pre-checks, `examples/replenishment/__main__.py`). Nothing was bound
  or read, and the refused call did not create the file.
- **Exit 1** = binding, read, or gate refusal after the file was
  selected. Also nothing was created or migrated — binding and reading
  never seed, reset, or migrate an existing file.

## Symptom table

| # | Symptom (exit, message) | Layer that refused | Meaning | Correction |
|---|---|---|---|---|
| 1 | Exit 2, `error: database file does not exist: ...` with a `fixture` hint (`read`/`decide`/`order`/`read-order`) | CLI path pre-check | Not seeded yet, or `--db` path is wrong | Seed with `fixture` at the exact `--db` path (SKILL.md step 2), then re-read. Do not "fix" by creating an empty file with a raw sqlite connect — that converts this clean exit 2 into symptom 5 |
| 2 | Exit 2, `error: database path is not a file: ...` with hint `--db must name an existing regular file` | CLI path pre-check | `--db` names a directory | Point `--db` at the regular SQLite file created by `fixture` |
| 3 | Exit 2, `refusing to overwrite existing database ... (choose a new file)` from `fixture` | Seed | Target path already exists; the old file was not touched | Choose a fresh file name for the new journey; never reset/migrate in place |
| 4 | Exit 2, `error: <command> needs exactly one of --db or --profile` | CLI backend selection | Neither or both backends selected | Pass exactly one. This skill is the `--db <path>` route; a `--profile` belongs to another backend's runbook and never falls back to SQLite |
| 5 | Exit 1, `error: database file ... could not be checked at the binding step before <read\|decide\|read-order\|ordering>: ...` with a valid/unlocked-file hint | Binding preflight (before any read/write) | File is not SQLite, or another process holds it locked. Not a write error, not `UNKNOWN`, no traceback | Use a `fixture`-created file; make sure no other process holds it. If you created the file with a bare `sqlite3.connect`, delete it and re-seed with `fixture` |
| 6 | Exit 1, `error: binding refused for ... before <read\|...>: binding refused: mapping_drift: ...` with a `fixture` hint | Binding preflight | Schema drifted from the bound mapping (missing/renamed table or column, e.g. no `suppliers`) | Use the `fixture`-created file. Hand-migrating the file to "match" is out of scope: seed defines the schema |
| 7 | Exit 1, `error: read failed for ... at the read step: product '...' has no readable '<field>' value.` (`decide`: `at the decide step`) | Typed read (binding already passed) | A stored field has the wrong type/value (e.g. `on_hand` stored as text) | Re-seed a fresh file and diagnose *which* step wrote the bad value. Do not hand-edit rows and expect the read to skip them |
| 8 | Exit 1, `error: ... has no readable target ...` / link-edge inconsistency on traversal or readback | Link traversal | A required Link's FK column points at a missing/other-tenant row, or the target row is not readable under the lab grants | Compare the stored FK columns with the seed values; check the id you passed. This is a data/link problem, not a connection problem |

## Not SQLite misconfiguration — do not reseed for these

| Symptom | What it actually is |
|---|---|
| `decide` exit 1, `error: function call refused: ...` | The Function call gate refused (permission/contract) after a successful read. On the lab wiring this indicates a code/wiring change, not a database problem |
| `order` exit 1, `DENIED: ...` / `UNKNOWN: ...` / committed-but-unreadable | Write-journey outcomes (engine refusal, unconfirmed outcome, readback failure). They belong to the order runbook; reseeding would destroy the ledger evidence needed to reconcile them |
| Correct exit 0 but unexpected values | You are reading a different file than you seeded, or the file was edited. Symptom 1's correction applies: confirm the exact `--db` path and the seed values (`product-1` 3/10, `product-2` 12/10) |

## Diagnostic order

1. Read the exit code: 2 → fix the path/selection; 1 → read which step
   the message names (`binding step`, `read step`, `decide step`).
2. Confirm `--db` is the file `fixture` printed when it seeded.
3. Confirm the schema is the seeded one (tables `warehouses`,
   `suppliers`, `products`, `purchase_orders`) before suspecting code.
4. Only then suspect declarations, mapping, or wiring — and re-run
   `check_binding` to see the sealed diagnostics.
