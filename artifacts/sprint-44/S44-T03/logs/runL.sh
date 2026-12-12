#!/usr/bin/env bash
# Route L runner: cwd = clean checkout copy. Logs to $LOGDIR.
set +e
LOGDIR="$1"
cd /f/ai-ml/codology/.tmp/s44t03/checkout || exit 99
export UV_PROJECT_ENVIRONMENT=.tmp/quickstart/venv
DB=.tmp/quickstart/replenishment.sqlite
KEY=s44t03-accept-1
LOG="$LOGDIR/L-journey.log"
WLOG="F:/ai-ml/codology/artifacts/sprint-44/S44-T03/logs/L-journey.log"
rm -f "$DB" .tmp/quickstart/err-write.sqlite .tmp/quickstart/err-empty.sqlite .tmp/quickstart/err-missing.sqlite
: > "$LOG"

runlevel() { # label, then command...
  local label="$1"; shift
  {
    echo "\$ $*"
    "$@"
    echo "EXIT_${label}=$?"
  } >> "$LOG" 2>&1
}

runlevel fixture uv run --locked --no-dev --extra host python -m examples.replenishment.fixture --db "$DB"
runlevel read uv run --locked --no-dev --extra host python -m examples.replenishment read --db "$DB"
runlevel decide uv run --locked --no-dev --extra host python -m examples.replenishment decide --db "$DB"

# independent read-only observer (system python, sqlite uri mode=ro)
observer() { # label db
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
try:
    cols = [r[1] for r in con.execute("pragma table_info(request_ledger)")]
    print("ledger_cols:", cols)
    for row in con.execute("select * from request_ledger"):
        print("ledger:", row)
except Exception as e:
    print("ledger_error:", e)
PYEOF
    echo "EXIT_${label}=$?"
  } >> "$LOG" 2>&1
}

observer obs_after_decide "$DB"

runlevel order1 uv run --locked --no-dev --extra host python -m examples.replenishment order --db "$DB" --request-key "$KEY"
ORDER_ID=$(python - "$WLOG" <<'PYEOF'
import json, re, sys
text = open(sys.argv[1], encoding="utf-8").read()
idx = text.rfind('EXIT_order1=')
seg = text[:idx]
m = re.search(r'"id":\s*"([0-9a-f]{32})"', seg)
print(m.group(1) if m else "")
PYEOF
)
ORDER_ID=$(printf '%s' "$ORDER_ID" | tr -d '\r')
echo "ORDER_ID=$ORDER_ID" | tee -a "$LOG"
# save first order JSON block to a file for diff against read-order
python - "$WLOG" "F:/ai-ml/codology/artifacts/sprint-44/S44-T03/logs/L-order1.json" "$ORDER_ID" <<'PYEOF'
import json, sys
text = open(sys.argv[1], encoding="utf-8").read()
idx = text.rfind('EXIT_order1=')
seg = text[:idx]
start = seg.rfind('\n{\n  "id":')
obj, end = json.JSONDecoder().raw_decode(seg[start+1:])
open(sys.argv[2], "w", encoding="utf-8").write(json.dumps(obj, ensure_ascii=False, indent=2) + "\n")
PYEOF

runlevel readorder uv run --locked --no-dev --extra host python -m examples.replenishment read-order --db "$DB" --order-id "$ORDER_ID"
# extract read-order JSON and diff with order1 JSON
{
  echo "\$ diff order1-json readorder-json"
  python - "$WLOG" "F:/ai-ml/codology/artifacts/sprint-44/S44-T03/logs/L-order1.json" <<'PYEOF'
import json, sys
text = open(sys.argv[1], encoding="utf-8").read()
a = json.load(open(sys.argv[2], encoding="utf-8"))
seg = text[text.rfind("EXIT_readorder="):] if "EXIT_readorder=" in text else text
# read-order block is between its command echo and EXIT_readorder=
start = text.find('$ uv run --locked --no-dev --extra host python -m examples.replenishment read-order')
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

runlevel replay uv run --locked --no-dev --extra host python -m examples.replenishment order --db "$DB" --request-key "$KEY"
observer obs_after_replay "$DB"

# --- error cases on separate files ---
ERRDB=.tmp/quickstart/err-missing.sqlite
rm -f "$ERRDB"
runlevel err_missing uv run --locked --no-dev --extra host python -m examples.replenishment order --db "$ERRDB" --request-key err-key-1
{ echo "\$ test ! -e $ERRDB"; test ! -e "$ERRDB" && echo "MISSING_FILE_NOT_CREATED" || echo "MISSING_FILE_CREATED_BAD"; echo "EXIT_missing_check=$?"; } >> "$LOG" 2>&1

runlevel err_empty_key uv run --locked --no-dev --extra host python -m examples.replenishment order --db "$DB" --request-key "  "

# schema-drift: empty sqlite file
python -c "import sqlite3; sqlite3.connect('.tmp/quickstart/err-empty.sqlite').close()"
runlevel err_schema uv run --locked --no-dev --extra host python -m examples.replenishment read --db .tmp/quickstart/err-empty.sqlite

# write-refused: fresh fixture + abort trigger on purchase_orders insert
runlevel errw_fixture uv run --locked --no-dev --extra host python -m examples.replenishment.fixture --db .tmp/quickstart/err-write.sqlite
python -c "import sqlite3; c=sqlite3.connect('.tmp/quickstart/err-write.sqlite'); c.execute(\"CREATE TRIGGER s44t03_abort BEFORE INSERT ON purchase_orders BEGIN SELECT RAISE(ABORT, 's44t03 write sabotage'); END\"); c.commit(); c.close(); print('trigger installed')"
runlevel err_write uv run --locked --no-dev --extra host python -m examples.replenishment order --db .tmp/quickstart/err-write.sqlite --request-key err-write-key-1
observer obs_after_write_error .tmp/quickstart/err-write.sqlite

echo "DONE_L" | tee -a "$LOG"
cat "$LOG"
