#!/usr/bin/env bash
set +e
LOGDIR=/f/ai-ml/codology/artifacts/sprint-44/S44-T03/logs
MAIN=/f/ai-ml/codology
CHECKOUT=$MAIN/.tmp/s44t03/checkout
STAGE=$MAIN/.tmp/s44t03/wheel-stage
VENV=.tmp/s44t03/wheel-venv
VENV_BASH=$MAIN/.tmp/s44t03/wheel-venv
LOG=$LOGDIR/R-journey.log
WLOG="F:/ai-ml/codology/artifacts/sprint-44/S44-T03/logs/R-journey.log"
: > "$LOG"

# --- build wheel in clean checkout (criterion 2 out-dir) ---
{
  echo "\$ (cd clean-checkout) uv build --wheel --out-dir .tmp/replenishment/dist"
  (cd "$CHECKOUT" && uv build --wheel --out-dir .tmp/replenishment/dist)
  echo "EXIT_build=$?"
  ls -l "$CHECKOUT/.tmp/replenishment/dist"
  sha256sum "$CHECKOUT"/.tmp/replenishment/dist/*.whl
} > "$LOGDIR/R-build.log" 2>&1
cat "$LOGDIR/R-build.log"

WHEEL=$(ls "$CHECKOUT"/.tmp/replenishment/dist/*.whl | head -1)
WHEEL_WIN=$(printf '%s' "$WHEEL" | sed 's|^/f/|F:/|')
echo "WHEEL=$WHEEL_WIN" >> "$LOG"

# --- fresh venv + non-editable install ---
rm -rf "$VENV"
{
  echo "\$ uv venv --python 3.13 $VENV"
  uv venv --python 3.13 "$VENV"
  echo "EXIT_venv=$?"
  echo "\$ uv pip install --python $VENV/Scripts/python.exe $WHEEL_WIN[host]"
  uv pip install --python "$VENV/Scripts/python.exe" "$WHEEL_WIN[host]"
  echo "EXIT_pip=$?"
  "$VENV/Scripts/python.exe" --version
  echo "EXIT_pyver=$?"
  uv pip list --python "$VENV/Scripts/python.exe"
} >> "$LOG" 2>&1

# --- stage example (same revision) in isolated cwd, no src/checkout on path ---
rm -rf "$STAGE"
mkdir -p "$STAGE/examples"
cp "$CHECKOUT/examples/__init__.py" "$STAGE/examples/__init__.py"
mkdir -p "$STAGE/examples/replenishment"
(cd "$CHECKOUT/examples/replenishment" && tar --exclude=__pycache__ -cf - .) | (cd "$STAGE/examples/replenishment" && tar -xf -)
{
  echo "\$ diff -r --brief checkout/examples/replenishment stage/examples/replenishment (excluding __pycache__)"
  diff -r --brief --exclude=__pycache__ "$CHECKOUT/examples/replenishment" "$STAGE/examples/replenishment" && echo STAGE_EXAMPLES_MATCH
  echo "\$ ls stage; test codology not in stage"
  ls -R "$STAGE" | head -30
  test ! -e "$STAGE/src" && echo NO_SRC_IN_STAGE
  test ! -e "$STAGE/codology" && echo NO_CODOLOGY_IN_STAGE
} >> "$LOG" 2>&1

PY="F:/ai-ml/codology/.tmp/s44t03/wheel-venv/Scripts/python.exe"
rm -f "$LOGDIR/R-order1.json"
DB=data/replenishment.sqlite
KEY=s44t03-wheel-1

runlevel() {
  local label="$1"; shift
  {
    echo "\$ (cwd=stage, PYTHONPATH unset) $PY -m $*"
    (cd "$STAGE" && unset PYTHONPATH && "$PY" -m "$@")
    echo "EXIT_${label}=$?"
  } >> "$LOG" 2>&1
}

{
  echo "\$ (cwd=stage) import origin check"
  (cd "$STAGE" && unset PYTHONPATH && "$PY" -c "import sys, codology, examples.replenishment; print('codology_file=', codology.__file__); print('examples_file=', examples.replenishment.__file__); print('python_exe=', sys.executable); print('python_version=', sys.version.split()[0]); print('sys_path='); [print(' ', p) for p in sys.path]")
  echo "EXIT_import_origin=$?"
  echo "\$ editable-probe: pth files under venv site-packages"
  ls "$VENV"/Lib/site-packages/*.pth 2>/dev/null || echo NO_PTH_FILES
  grep -l "codology" "$VENV"/Lib/site-packages/*.pth 2>/dev/null || echo NO_EDITABLE_PTH_FOR_CODOLOGY
  ls -d "$VENV"/Lib/site-packages/codology* 2>/dev/null
  cat "$VENV"/Lib/site-packages/codology-*/direct_url.json 2>/dev/null || echo NO_DIRECT_URL
} >> "$LOG" 2>&1

observer() {
  local label="$1" db="$2"
  {
    echo "\$ observer-ro $label $db"
    python - "$db" <<'PYEOF'
import sqlite3, sys
path = sys.argv[1].replace("\\", "/")
con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
print("purchase_orders:", con.execute("select count(*) from purchase_orders").fetchone()[0])
print("request_ledger:", con.execute("select count(*) from request_ledger").fetchone()[0])
for row in con.execute("select tenant, id, product_id, quantity, request_key from purchase_orders order by id"):
    print("po:", row)
for row in con.execute("select tenant, principal, action, request_key, status from request_ledger"):
    print("ledger:", row)
PYEOF
    echo "EXIT_${label}=$?"
  } >> "$LOG" 2>&1
}

rm -f "$STAGE/$DB"
runlevel fixture examples.replenishment.fixture --db "$DB"
runlevel read examples.replenishment read --db "$DB"
runlevel decide examples.replenishment decide --db "$DB"
observer obs_after_decide "F:/ai-ml/codology/.tmp/s44t03/wheel-stage/$DB"
runlevel order1 examples.replenishment order --db "$DB" --request-key "$KEY"

ORDER_ID=$(python - "$WLOG" <<'PYEOF'
import re, sys
text = open(sys.argv[1], encoding="utf-8").read()
idx = text.rfind('EXIT_order1=')
seg = text[:idx]
m = re.search(r'"id":\s*"([0-9a-f]{32})"', seg)
print(m.group(1) if m else "")
PYEOF
)
ORDER_ID=$(printf '%s' "$ORDER_ID" | tr -d '\r')
echo "ORDER_ID=$ORDER_ID" >> "$LOG"
python - "$WLOG" "F:/ai-ml/codology/artifacts/sprint-44/S44-T03/logs/R-order1.json" <<'PYEOF'
import json, sys
text = open(sys.argv[1], encoding="utf-8").read()
idx = text.rfind('EXIT_order1=')
seg = text[:idx]
start = seg.rfind('\n{\n  "id":')
obj, end = json.JSONDecoder().raw_decode(seg[start+1:])
open(sys.argv[2], "w", encoding="utf-8").write(json.dumps(obj, ensure_ascii=False, indent=2) + "\n")
PYEOF

runlevel readorder examples.replenishment read-order --db "$DB" --order-id "$ORDER_ID"
{
  echo "\$ diff order1-json readorder-json"
  python - "$WLOG" "F:/ai-ml/codology/artifacts/sprint-44/S44-T03/logs/R-order1.json" <<'PYEOF'
import json, sys
text = open(sys.argv[1], encoding="utf-8").read()
a = json.load(open(sys.argv[2], encoding="utf-8"))
start = text.find('read-order --db')
end = text.find('EXIT_readorder=', start)
block = text[start:end]
jstart = block.find('\n{\n')
b = None
if jstart >= 0:
    b, _ = json.JSONDecoder().raw_decode(block[jstart+1:])
print("MATCH" if a == b else f"MISMATCH order1={a} readorder={b}")
PYEOF
  echo "EXIT_diff=$?"
} >> "$LOG" 2>&1

runlevel replay examples.replenishment order --db "$DB" --request-key "$KEY"
observer obs_after_replay "F:/ai-ml/codology/.tmp/s44t03/wheel-stage/$DB"

# write-refused error case on separate stage file
runlevel errw_fixture examples.replenishment.fixture --db data/err-write.sqlite
(cd "$STAGE" && python -c "import sqlite3; c=sqlite3.connect('data/err-write.sqlite'); c.execute(\"CREATE TRIGGER s44t03_abort BEFORE INSERT ON purchase_orders BEGIN SELECT RAISE(ABORT, 's44t03 write sabotage'); END\"); c.commit(); c.close(); print('trigger installed')")
runlevel err_write examples.replenishment order --db data/err-write.sqlite --request-key err-write-key-1
observer obs_after_write_error "F:/ai-ml/codology/.tmp/s44t03/wheel-stage/data/err-write.sqlite"

echo "DONE_R" >> "$LOG"
grep -n "EXIT_\|ORDER_ID=\|MATCH\|replay:\|codology_file=\|examples_file=\|purchase_orders:\|request_ledger:\|WHEEL=" "$LOG" || true
