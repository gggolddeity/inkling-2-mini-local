"""Reference solutions for the hard tier (see solutions.py)."""

SOLUTIONS = {}

SOLUTIONS["hard_performance_fix"] = r"""
cat > pairs.py <<'EOF'
from collections import Counter


def count_pairs(nums, target):
    seen = Counter()
    count = 0
    for x in nums:
        count += seen[target - x]
        seen[x] += 1
    return count


def repeated_items(items):
    counts = Counter(items)
    out, done = [], set()
    for x in items:
        if counts[x] > 1 and x not in done:
            done.add(x)
            out.append(x)
    return out
EOF
"""

SOLUTIONS["hard_expression_parser"] = r"""
cat > calc.py <<'EOF'
def evaluate(expr):
    tokens = _tokenize(expr)
    pos = [0]

    def peek():
        return tokens[pos[0]] if pos[0] < len(tokens) else None

    def take():
        tok = peek()
        pos[0] += 1
        return tok

    def expression():
        value = term()
        while peek() in ("+", "-"):
            value = value + term() if take() == "+" else value - term()
        return value

    def term():
        value = unary()
        while peek() in ("*", "/"):
            if take() == "*":
                value *= unary()
            else:
                value /= unary()
        return value

    def unary():
        if peek() in ("+", "-"):
            return unary() if take() == "+" else -unary()
        return power()

    def power():
        base = atom()
        if peek() == "^":
            take()
            return base ** unary()
        return base

    def atom():
        tok = take()
        if isinstance(tok, float):
            return tok
        if tok == "(":
            value = expression()
            if take() != ")":
                raise ValueError("missing )")
            return value
        raise ValueError("unexpected token %r" % (tok,))

    result = expression()
    if pos[0] != len(tokens):
        raise ValueError("trailing input")
    return result


def _tokenize(expr):
    out, i = [], 0
    while i < len(expr):
        ch = expr[i]
        if ch.isspace():
            i += 1
        elif ch in "+-*/^()":
            out.append(ch)
            i += 1
        elif ch.isdigit() or ch == ".":
            j = i
            while j < len(expr) and (expr[j].isdigit() or expr[j] == "."):
                j += 1
            text = expr[i:j]
            if text.count(".") > 1 or text == ".":
                raise ValueError("bad number %r" % text)
            out.append(float(text))
            i = j
        else:
            raise ValueError("unknown character %r" % ch)
    if not out:
        raise ValueError("empty expression")
    return out
EOF
"""

SOLUTIONS["hard_transactional_store"] = r"""
cat > store.py <<'EOF'
class Store:
    def __init__(self):
        self.data = {}
        self.stack = []

    def execute(self, command):
        parts = command.split(" ")
        name, args = parts[0], parts[1:]
        if any(a == "" for a in parts):
            return "ERROR"
        if name == "SET" and len(args) == 2:
            self.data[args[0]] = args[1]
            return "OK"
        if name == "GET" and len(args) == 1:
            return self.data.get(args[0], "NULL")
        if name == "DELETE" and len(args) == 1:
            self.data.pop(args[0], None)
            return "OK"
        if name == "COUNT" and len(args) == 1:
            return str(sum(1 for v in self.data.values() if v == args[0]))
        if name == "BEGIN" and not args:
            self.stack.append(dict(self.data))
            return "OK"
        if name == "ROLLBACK" and not args:
            if not self.stack:
                return "NO TRANSACTION"
            self.data = self.stack.pop()
            return "OK"
        if name == "COMMIT" and not args:
            if not self.stack:
                return "NO TRANSACTION"
            self.stack = []
            return "OK"
        return "ERROR"
EOF
"""

SOLUTIONS["hard_reconciliation"] = r"""
python3 - <<'EOF'
import csv, datetime, json
bank, ledger = {}, {}
for r in csv.DictReader(open("bank.csv", encoding="utf-8"), delimiter=";"):
    cents = round(float(r["amount"].replace(" ", "").replace(",", ".")) * 100)
    bank[r["reference"].strip().upper()] = (datetime.datetime.strptime(r["date"], "%d.%m.%Y").date(), cents)
for r in csv.DictReader(open("ledger.csv", encoding="utf-8")):
    ledger[r["reference"].strip().upper()] = (datetime.date.fromisoformat(r["date"]), int(r["amount_cents"]))
out = {"matched": 0, "only_bank": sorted(set(bank) - set(ledger)), "only_ledger": sorted(set(ledger) - set(bank)),
       "amount_mismatch": [], "date_mismatch": []}
for ref in sorted(set(bank) & set(ledger)):
    (bd, bc), (ld, lc) = bank[ref], ledger[ref]
    if bc != lc:
        out["amount_mismatch"].append(ref)
    elif abs((bd - ld).days) > 2:
        out["date_mismatch"].append(ref)
    else:
        out["matched"] += 1
json.dump(out, open("reconcile.json", "w"), indent=1)
EOF
"""

SOLUTIONS["hard_incident_tracing"] = r"""
python3 - <<'EOF'
import datetime, glob, json, re
rows = []
for p in glob.glob("logs/*.log"):
    for line in open(p):
        m = re.match(r"(\S+)Z service=(\w+) level=(\w+) req=(\w+)", line)
        if m:
            rows.append((datetime.datetime.fromisoformat(m.group(1)), m.group(2), m.group(3), m.group(4)))
rows.sort()
failed = {r[3] for r in rows if r[1] == "gateway" and r[2] == "ERROR"}
root, seen, first, last = {}, set(), {}, {}
for ts, svc, lvl, req in rows:
    first.setdefault(req, ts)
    last[req] = ts
    if req in failed and lvl == "ERROR" and svc != "gateway" and req not in seen:
        seen.add(req)
        root[svc] = root.get(svc, 0) + 1
dur = {r: int(round((last[r] - first[r]).total_seconds() * 1000)) for r in first}
worst = max(dur, key=lambda r: (dur[r], r))
json.dump({"failed_requests": len(failed), "root_cause_counts": root, "slowest_request": worst,
           "slowest_ms": dur[worst]}, open("incident.json", "w"), indent=1)
EOF
"""

SOLUTIONS["hard_refactor_locked"] = r"""
cat > report.py <<'EOF'
import json
import sys


def line_total(r):
    d = min(r.get("discount", 0), 50)
    line = r["qty"] * r["price"]
    line = line - line * d / 100.0
    if r.get("express"):
        line = line + 4.5
    return d, round(line + 1e-9, 2)


def flag_for(line):
    if line > 500:
        return " !!"
    if line < 5:
        return " ?"
    return ""


def short_name(nm):
    return nm[:13] + "~" if len(nm) > 14 else nm


def row_lines(rows):
    out, tot, cnt, byc, worst = [], 0, 0, {}, None
    for r in rows:
        if r.get("skip"):
            continue
        d, line = line_total(r)
        tot, cnt = tot + line, cnt + 1
        entry = byc.setdefault(r.get("category", "misc"), [0, 0.0])
        entry[0] += 1
        entry[1] += line
        if worst is None or line < worst[1]:
            worst = (r["name"], line)
        out.append("%-14s %4d x %8.2f -%2d%% = %10.2f%s" % (short_name(r["name"]), r["qty"], r["price"], d, line,
                                                           flag_for(line)))
    return out, tot, cnt, byc, worst


def category_lines(byc, tot):
    out = []
    for c in sorted(byc):
        share = byc[c][1] * 100.0 / tot if tot > 0 else 0.0
        out.append("  %-10s %3d items %10.2f (%5.1f%%)" % (c, byc[c][0], byc[c][1], share))
    return out


def footer_lines(tot, cnt, worst):
    out = ["TOTAL %d items %.2f" % (cnt, tot)]
    if cnt > 0:
        out.append("AVERAGE %.2f" % (tot / cnt))
        out.append("SMALLEST %s %.2f" % (worst[0], worst[1]))
    else:
        out.append("NO DATA")
    if tot > 1000:
        out.append("NOTE: large order, manager approval required")
    return out


def generate(data):
    out = ["REPORT " + data["title"].upper(), "=" * (7 + len(data["title"]))]
    rows, tot, cnt, byc, worst = row_lines(data["rows"])
    out += rows + ["-" * 46] + category_lines(byc, tot) + ["-" * 46] + footer_lines(tot, cnt, worst)
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    with open(sys.argv[1], encoding="utf-8") as f:
        sys.stdout.write(generate(json.load(f)))
EOF
"""
