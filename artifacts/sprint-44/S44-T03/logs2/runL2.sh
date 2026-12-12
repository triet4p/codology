#!/usr/bin/env bash
set +e
LOGDIR=/f/ai-ml/codology/artifacts/sprint-44/S44-T03/logs2
cd /f/ai-ml/codology/.tmp/s44t03r2/checkout || exit 99
export UV_PROJECT_ENVIRONMENT=.tmp/quickstart/venv
DB=.tmp/quickstart/replenishment.sqlite
KEY=s44t03r2-accept-1
LOG="$LOGDIR/r2-L-journey.log"
WLOG="F:/ai-ml/codology/artifacts/sprint-44/S44-T03/logs2/r2-L-journey.log"
rm -f "$DB" .tmp/quickstart/err-write.sqlite .tmp/quickstart/err-empty.sqlite .tmp/quickstart/err-missing.sqlite
: > "$LOG"

runlevel() {
  local label="$1"; shift
  { echo "\$ $*"; "$@"; echo "EXIT_${label}=$?"; } >> "$LOG" 2>&1
}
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

# sync first (logged separately)
{ echo '$ uv sync --locked --no-dev'; uv sync --locked --no-dev; echo "EXIT_SYNC=$?"; } > "$LOGDIR/r2-L-sync.log" 2>&1

runlevel fixture uv run --locked --no-dev python -m examples.replenishment.fixture --db "$DB"
runlevel read uv run --locked --no-dev python -m examples.replenishment read --db "$DB"
runlevel decide uv run --locked --no-dev python -m examples.replenishment decide --db "$DB"
observer obs_after_decide "$DB"
runlevel order1 uv run --locked --no-dev python -m examples.replenishment order --db "$DB" --request-key "$KEY"

ORDER_ID=$(python - "$WLOG" <<'PYEOF'
import re, sys
text = open(sys.argv[1], encoding="utf-8").read()
seg = text[:text.rfind('EXIT_order1=')]
m = re.search(r'"id":\s*"([0-9a-f]{32})"', seg)
print(m.group(1) if m else "")
PYEOF
)
ORDER_ID=$(printf '%s' "$ORDER_ID" | tr -d '\r')
echo "ORDER_ID=$ORDER_ID" >> "$LOG"
python - "$WLOG" "F:/ai-ml/codology/artifacts/sprint-44/S44-T03/logs2/r2-L-order1.json" <<'PYEOF'
import json, sys
text = open(sys.argv[1], encoding="utf-8").read()
seg = text[:text.rfind('EXIT_order1=')]
start = seg.rfind('\n{\n  "id":')
obj, end = json.JSONDecoder().raw_decode(seg[start+1:])
open(sys.argv[2], "w", encoding="utf-8").write(json.dumps(obj, ensure_ascii=False, indent=2) + "\n")
PYEOF

runlevel readorder uv run --locked --no-dev python -m examples.replenishment read-order --db "$DB" --order-id "$ORDER_ID"
{
  echo "\$ diff order1-json readorder-json"
  python - "$WLOG" "F:/ai-ml/codology/artifacts/sprint-44/S44-T03/logs2/r2-L-order1.json" <<'PYEOF'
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

runlevel replay uv run --locked --no-dev python -m examples.replenishment order --db "$DB" --request-key "$KEY"
observer obs_after_replay "$DB"

ERRDB=.tmp/quickstart/err-missing.sqlite
rm -f "$ERRDB"
runlevel err_missing uv run --locked --no-dev python -m examples.replenishment order --db "$ERRDB" --request-key err-key-1
{ echo "\$ test ! -e $ERRDB"; test ! -e "$ERRDB" && echo "MISSING_FILE_NOT_CREATED" || echo "MISSING_FILE_CREATED_BAD"; } >> "$LOG" 2>&1
runlevel err_empty_key uv run --locked --no-dev python -m examples.replenishment order --db "$DB" --request-key "  "
python -c "import sqlite3; sqlite3.connect('.tmp/quickstart/err-empty.sqlite').close()"
runlevel err_schema uv run --locked --no-dev python -m examples.replenishment read --db .tmp/quickstart/err-empty.sqlite
runlevel errw_fixture uv run --locked --no-dev python -m examples.replenishment.fixture --db .tmp/quickstart/err-write.sqlite
python -c "import sqlite3; c=sqlite3.connect('.tmp/quickstart/err-write.sqlite'); c.execute(\"CREATE TRIGGER s44t03_abort BEFORE INSERT ON purchase_orders BEGIN SELECT RAISE(ABORT, 's44t03 write sabotage'); END\"); c.commit(); c.close(); print('trigger installed')"
runlevel err_write uv run --locked --no-dev python -m examples.replenishment order --db .tmp/quickstart/err-write.sqlite --request-key err-write-key-1
observer obs_after_write_error .tmp/quickstart/err-write.sqlite
echo DONE_L2 >> "$LOG"
grep -n "EXIT_\|ORDER_ID=\|MATCH\|replay:\|purchase_orders:\|request_ledger:\|MISSING\|error:" "$LOG" || true
