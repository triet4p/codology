# Repository Guidelines

Before working, consult applicable rules in `~/.agents/rules/` and follow higher-priority instructions when they conflict.

## Project Overview

Codology provides declarative, typed, versioned static modeling primitives for ontology-as-code applications: business entities, relationships, and behavior.

## Architecture & Data Flow

- `src/codology/declarations/` defines backend-independent metadata. `model/loading.py` collects and validates declarations; `model/linking.py` resolves references, visibility, and handler contracts without executing handlers.
- `actions/engine.py` validates authority and scope, resolves references, executes handlers in a scoped unit of work, and commits a guarded transaction. Request-key replay returns the stored result.
- `host/invoke.py` applies host-side session and grant checks before invocation and separately gates result access. Keep host authority and adapters outside the portable package boundary; importing `codology` must not require a database or backend SDK.

## Key Directories

- `src/codology/` — library (the only wheel content): declarations, model, read, actions, host, built-in adapters, `adapter_sdk`, author, `artifacts` (module), plugins.
- `tests/` — pytest regression, incl. import-boundary checks and `typing/`.
- `examples/` — runnable learning scenarios, one directory per scenario.
- `conformance/` — contract/capability harness (`python -m conformance`); not a product support claim.
- `consumer_packages/`, `adapter_packages/` — independently installable consumer/reference-adapter distributions with their own `pyproject.toml`; not in the core wheel.
- `docs/dev/` — developer docs (start at `docs/dev/README.md`); `docs/official/` design canon; `docs/sprint-plans/` plans.
- `.github/workflows/` — CI. `skills/` — published agentic skills (when created).
- Repo map: `docs/dev/source-layout.md` is the single directory map — consult it before adding/moving directories. Repo-root `artifacts/` is local worker evidence (gitignored), unlike the `src/codology/artifacts/` library module. Never re-track repo-root `artifacts/`: do not `git add -f` it, and if `git ls-files artifacts/` shows tracked files or `artifacts/` appears staged, stop and report rather than committing locally-kept records.

## Development Commands

```sh
uv sync
uv run pytest tests/<relevant_test_file>.py
uv run pyright
uv run ruff check .
uv run ruff format --check .
uv run python -m examples.procurement_finance
uv build
```

See `docs/dev/testing.md` for focused checks and other example and conformance commands.

## Code Conventions & Common Patterns

- Preserve the separation between pure declarations, static load/link, runtime execution, and host/adapter authority. Link inspects handlers; execution happens later.
- Follow existing typed interfaces and local patterns; Pyright runs in strict mode. Ruff targets Python 3.13, uses a 100-character line length, and enforces import sorting and lint rules.
- Keep credentials and provider dependencies out of declarations and the portable package boundary.

## Important Files

- `pyproject.toml` — dependencies, extras, build, pytest, Pyright, and Ruff configuration.
- `src/codology/__init__.py` — public package boundary and version.
- `src/codology/model/loading.py`, `src/codology/model/linking.py` — static model pipeline.
- `src/codology/actions/engine.py`, `src/codology/host/invoke.py` — action execution and host authorization.

## Runtime/Tooling Preferences

Use Python 3.13 and `uv`; `uv sync` installs the editable package and development dependencies. Hatchling builds the package. Optional `host` and `postgres` extras provide integration dependencies.

## Testing & QA

Use pytest for behavior changes, preferring affected test files and caller tests. Run relevant scoped Pyright checks and Ruff for changed code. `docs/dev/testing.md` documents broader checks, import boundaries, and conformance; it also notes existing repository-wide Pyright errors. No coverage threshold is specified in the inspected configuration.

## aw-swe (balanced, project-local — all sprints from S61 onward)

This is not a one-off pilot: it applies throughout the upcoming sprints (S61+) and stays in force until the owner revokes it. **Suspended by owner 2026-12-26**: aw-swe lanes are paused (too slow in practice) until the owner re-enables them — use the native repo gates (pytest/Pyright/Ruff) only and do not run `aw-swe check`/`scope`/`receipt` meanwhile. Vendored catalog, lock, policy, and existing scope manifests stay in the tree untouched. Prefer the aw-swe lanes at every assigned boundary — scope manifest before Full-route work, `receipt capture/verify` at freeze/review/checkpoint, `aw-swe check` on committed pairs at handoff — as a supplementary gate alongside, never instead of, the repo pytest/Pyright/Ruff gates.

- Tool: `aw-swe` 1.0.4 on PATH; route intent through the `aw-swe-cli` skill to exactly one lane, and treat `<lane> --help` as the authority for flags and exit codes. Skills bundle drift: `aw-swe skills status` (clean at 1.0.4 adoption).
- Vendored catalog: `rules/*.toml` from `aw-swe catalog init --trigger python` plus `aw-swe.lock` (records Ruff minimum 0.11.13 — since 1.0.4 CFG-002 treats the lock value as a minimum, so the repo Ruff 0.17.6 satisfies it; the lock itself is written only by `catalog init` from the binary, never hand-edited). Never hand-edit vendored records — re-vendor to update (a differing record needs `--force`). Bases older than the vendoring commit report incomplete (exit 2); that is expected, not a failure to hide.
- Policy: `.swe/policy.toml` currently declares no subsection. A `[python_floor]` subsection bound to `regression.yml` step `pyright` was tried in the pilot and removed under 1.0.4: upstream's floor expects one fixed command shape (`python -m pytest --doctest-glob=test_*.txt` + stage paths) plus a `tools/python-floor.lock` at base, so our `uv run --locked pyright` step could never bind and protected `check` went incomplete (exit 2). Re-declare a floor only when upstream accepts generic stage commands or this repo declares a matching stage. Add no other subsection or trigger without a stated reason.
- Usage: Full-route tasks freeze candidates with `receipt capture/verify` and judge scope from a committed manifest read at the approved ref, never the candidate copy; a machine verdict is never a reviewer PASS. Run `aw-swe check --changed <B> --head <H> --json` only on deliberately chosen committed pairs, and relay the whole JSON object plus exit code.
- Exits: `2` means incomplete/not measured — never drop inputs, pins, or required runs to force green; state it in the handoff. `1` means completed runs with blocking findings — report them.
- Known friction (upstream, do not work around by editing vendored rules): `aw-swe doctor` exits 2 on the vendored subset because replay fixtures are not embedded in the binary; do not gate on `doctor` until fixtures are vendored and committed.
- Tool friction found while working: open an issue at `triet4p/awesome-swe` with `gh issue create -R triet4p/awesome-swe` **in the same session** (command, exit code, relevant output) and reference the issue URL in the handoff/plan. Do not accumulate friction silently; re-check open issue status at sprint boundaries and update this section when upstream resolves or changes behavior.
- Advisory until the rule-selection divergence is resolved upstream: the pin half was fixed in 1.0.4 (pin became a minimum, upstream #21 closed), but a 1.0.4 retest on a repo-green historical pair still returned verdict 1 — 70×RUF100 from the catalog `--select F401,RUF100` against repo noqa usage plus 2×DEP-004 file-budget (follow-up commented on #21). Report such findings; the repo CI gates (Ruff 0.17.6/Pyright/pytest) remain the merge gate until selection reconciliation lands, after which the owner decides whether `check` becomes blocking.
