#!/usr/bin/env bash
# Focused-fault harness: chứng minh từng cổng của .github/workflows/regression.yml
# fail thật (exit != 0, đúng lý do) khi có fault cố tình, rồi khôi phục nguyên trạng.
# Chạy từ gốc repo:  bash artifacts/sprint-36/workers/S36-T09-A1-evidence/run_fault_proofs.sh [section ...]
# Không truyền section = chạy tất cả (kể cả scoped-fault và clean default — dài).
# Mỗi section ghi log cùng thư mục cluster này và in một dòng SUMMARY.
# Mutate bằng .tmp/t09-faults/mutate.py (byte-preserving); khôi phục bằng
# git checkout và đối chiếu sha256 trước/sau — file tracked phải sạch sau mỗi section.
set -u
cd "$(git rev-parse --show-toplevel)"
EV="artifacts/sprint-36/workers/S36-T09-A1-evidence"
FT=".tmp/t09-faults"
mkdir -p "$EV" "$FT"
SUMMARY="$EV/SUMMARY.txt"

sha() { sha256sum "$1" | cut -d' ' -f1; }

run_logged() { # <log> <cmd...>
  local log="$1"; shift
  echo "\$ $*" | tee "$log"
  "$@" 2>&1 | tee -a "$log"
  RUN_EXIT=${PIPESTATUS[0]}
}

restore() { # <path> <sha_before> <section>
  git checkout -- "$1"
  local after
  after=$(sha "$1")
  if [ "$after" = "$2" ]; then
    echo "SECTION $3 restored=OK sha256=$after" | tee -a "$SUMMARY"
  else
    echo "SECTION $3 restored=MISMATCH before=$2 after=$after" | tee -a "$SUMMARY"
  fi
}

mutate() { # <section-log...> handled by caller; mutator via uv run --locked
  uv run --locked python "$FT/mutate.py" "$@" || { echo "MUTATION FAILED: $*" | tee -a "$SUMMARY"; exit 3; }
}

section() {
  case ",${SECTIONS}," in *",$1,"*) return 0 ;; *) return 1 ;; esac
}
SECTIONS="${*:-01,02,03,04,05,06,07,08,09,10,11,12}"
# normalize space-separated args to comma list
SECTIONS=$(echo "$SECTIONS" | tr ' ' ',')

RUFF_SCOPE="src/codology/adapters/sqlite src/codology/actions tests/test_query.py tests/test_transaction.py"
PYRIGHT_SCOPE="src/codology/adapters/sqlite/migration_plan.py src/codology/adapters/sqlite/link_routes.py src/codology/adapters/sqlite/provider.py src/codology/actions/engine.py tests/test_query.py tests/test_transaction.py"

if section 01; then
  B=$(sha tests/test_query.py)
  mutate append tests/test_query.py "$FT/snippet_ruff_lint.txt"
  run_logged "$EV/01-ruff-lint-fault.log" uv run --locked ruff check $RUFF_SCOPE
  echo "SECTION 01 ruff-lint-fault exit=$RUN_EXIT expect=1 fault=F401:_t09_unused_fault" | tee -a "$SUMMARY"
  restore tests/test_query.py "$B" 01
fi

if section 02; then
  B=$(sha tests/test_query.py)
  mutate append tests/test_query.py "$FT/snippet_ruff_format.txt"
  run_logged "$EV/02-ruff-format-fault.log" uv run --locked ruff format --check $RUFF_SCOPE
  echo "SECTION 02 ruff-format-fault exit=$RUN_EXIT expect=1 fault=test_query.py:would-reformat" | tee -a "$SUMMARY"
  restore tests/test_query.py "$B" 02
fi

if section 03; then
  B=$(sha tests/test_query.py)
  mutate append tests/test_query.py "$FT/snippet_pyright.txt"
  run_logged "$EV/03-pyright-fault.log" uv run --locked pyright $PYRIGHT_SCOPE
  echo "SECTION 03 pyright-fault exit=$RUN_EXIT expect=1 fault=test_query.py:_t09_type_fault" | tee -a "$SUMMARY"
  restore tests/test_query.py "$B" 03
fi

if section 04; then
  B=$(sha tests/test_annotations.py)
  mutate replace tests/test_annotations.py '== {"budget": "FinanceBudget"}' '== {"budget": "T09FaultWrong"}'
  run_logged "$EV/04-fast-lane-fault.log" uv run --locked python tests/run_tiers.py --lane fast
  echo "SECTION 04 fast-fault exit=$RUN_EXIT expect=1 fault=assert-flip:test_annotations" | tee -a "$SUMMARY"
  restore tests/test_annotations.py "$B" 04
fi

if section 05; then
  B=$(sha tests/test_annotations.py)
  mutate replace tests/test_annotations.py \
    'def test_raw_annotations_keep_forward_references_as_written() -> None:' \
    $'@pytest.mark.skip(reason="t09 fault proof")\ndef test_raw_annotations_keep_forward_references_as_written() -> None:'
  run_logged "$EV/05-skip-fault.log" uv run --locked python tests/run_tiers.py --lane fast
  echo "SECTION 05 skip-fault exit=$RUN_EXIT expect=1 fault=1-skipped-in-required-lane" | tee -a "$SUMMARY"
  restore tests/test_annotations.py "$B" 05
fi

if section 06; then
  B=$(sha src/codology/actions/outbox.py)
  mutate append src/codology/actions/outbox.py "$FT/snippet_import.txt"
  run_logged "$EV/06-import-boundary-fault.log" uv run --locked python tests/run_tiers.py --lane import-boundary
  echo "SECTION 06 import-fault exit=$RUN_EXIT expect=1 fault=outbox->relay" | tee -a "$SUMMARY"
  restore src/codology/actions/outbox.py "$B" 06
fi

if section 07; then
  B=$(sha tests/test_conformance_harness.py)
  mutate replace tests/test_conformance_harness.py 'result.status is CaseStatus.PASSED' 'result.status is CaseStatus.FAILED'
  run_logged "$EV/07-conformance-fault.log" uv run --locked python tests/run_tiers.py --lane conformance-subset
  echo "SECTION 07 conformance-fault exit=$RUN_EXIT expect=1 fault=expected-PASSED-to-FAILED" | tee -a "$SUMMARY"
  restore tests/test_conformance_harness.py "$B" 07
fi

if section 08; then
  uv run --locked python "$FT/gen_configs.py" | tee -a "$SUMMARY"
  run_logged "$EV/08-count-mismatch-fault.log" uv run --locked python tests/run_tiers.py --check --config "$FT/badcount.json"
  echo "SECTION 08 count-mismatch exit=$RUN_EXIT expect=1 fault=fast-expected-999-vs-14" | tee -a "$SUMMARY"
fi

if section 09; then
  run_logged "$EV/09-empty-lane-fault.log" uv run --locked python tests/run_tiers.py --lane empty-fault --config "$FT/empty.json"
  echo "SECTION 09 empty-lane exit=$RUN_EXIT expect=1 fault=collected-0" | tee -a "$SUMMARY"
fi

if section 10; then
  run_logged "$EV/10-bad-config-fault.log" uv run --locked python tests/run_tiers.py --check --config "$FT/bad.json"
  echo "SECTION 10 bad-config exit=$RUN_EXIT expect=2 fault=malformed-json" | tee -a "$SUMMARY"
fi

if section 11; then
  B=$(sha tests/test_query.py)
  mutate replace tests/test_query.py 'assert page.count == 0' 'assert page.count == 999'
  run_logged "$EV/11-scoped-lane-fault.log" uv run --locked python tests/run_tiers.py --lane scoped
  echo "SECTION 11 scoped-fault exit=$RUN_EXIT expect=1 fault=assert-flip:test_query" | tee -a "$SUMMARY"
  restore tests/test_query.py "$B" 11
fi

if section 12; then
  run_logged "$EV/12a-clean-ruff-check.log" uv run --locked ruff check $RUFF_SCOPE
  echo "SECTION 12a clean-ruff-check exit=$RUN_EXIT expect=1-preexisting" | tee -a "$SUMMARY"
  run_logged "$EV/12b-clean-ruff-format.log" uv run --locked ruff format --check $RUFF_SCOPE
  echo "SECTION 12b clean-ruff-format exit=$RUN_EXIT expect=1-preexisting" | tee -a "$SUMMARY"
  run_logged "$EV/12c-clean-pyright.log" uv run --locked pyright $PYRIGHT_SCOPE
  echo "SECTION 12c clean-pyright exit=$RUN_EXIT expect=1-preexisting" | tee -a "$SUMMARY"
  run_logged "$EV/12d-clean-tier-check.log" uv run --locked python tests/run_tiers.py --check
  echo "SECTION 12d clean-tier-check exit=$RUN_EXIT expect=0" | tee -a "$SUMMARY"
  run_logged "$EV/12e-clean-default-lane.log" uv run --locked python tests/run_tiers.py --lane default
  echo "SECTION 12e clean-default exit=$RUN_EXIT expect=0" | tee -a "$SUMMARY"
fi

echo "HARNESS DONE" | tee -a "$SUMMARY"
git status --porcelain -- src tests conformance examples
