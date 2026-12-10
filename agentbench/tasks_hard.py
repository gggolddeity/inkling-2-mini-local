"""Hard tier of the agentic task pool: longer, multi-constraint tasks with stricter hidden checks.

Imported after tasks.py; every task is appended to tasks.TASKS with tier="hard".
"""
import json
import random

import tasks as _t

task, check = _t.task, _t.check


def hard(**kw):
    kw.setdefault("tier", "hard")
    kw.setdefault("max_minutes", 25)
    task(**kw)


# ---------------------------------------------------------------- H1. make quadratic code fast, keep semantics
PAIRS_PY = '''def count_pairs(nums, target):
    """Number of index pairs (i, j) with i < j and nums[i] + nums[j] == target."""
    count = 0
    for i in range(len(nums)):
        for j in range(i + 1, len(nums)):
            if nums[i] + nums[j] == target:
                count += 1
    return count


def repeated_items(items):
    """Items that occur more than once, in the order of their first occurrence, each listed once."""
    out = []
    for i, x in enumerate(items):
        if x in items[i + 1:] and x not in out:
            out.append(x)
    return out
'''
hard(id="hard_performance_fix", category="hard",
     prompt="The two functions in pairs.py are correct but far too slow: bench.py needs minutes on lists of "
            "200,000 elements. Rewrite both so that each handles 200,000 elements in well under one second, "
            "without changing their results for any input (including duplicates and negative numbers) and "
            "without changing their names or signatures.",
     files={"pairs.py": PAIRS_PY,
            "bench.py": "import random, time\nfrom pairs import count_pairs, repeated_items\n\n"
                        "nums = [random.randrange(-1000, 1000) for _ in range(200000)]\nt = time.time()\n"
                        "print(count_pairs(nums, 10), repeated_items(nums)[:5], round(time.time() - t, 2), 's')\n"},
     check=check(r'''
import random, time
sys.path.insert(0, ".")
try:
    import pairs
except Exception as e:
    fail("cannot import pairs: %r" % e)
def ref_pairs(nums, target):
    return sum(1 for i in range(len(nums)) for j in range(i + 1, len(nums)) if nums[i] + nums[j] == target)
def ref_rep(items):
    out = []
    for i, x in enumerate(items):
        if x in items[i + 1:] and x not in out: out.append(x)
    return out
rnd = random.Random(1)
for _ in range(300):
    n = rnd.randrange(0, 25)
    nums = [rnd.randrange(-6, 7) for _ in range(n)]
    tgt = rnd.randrange(-8, 9)
    if pairs.count_pairs(list(nums), tgt) != ref_pairs(nums, tgt): fail("count_pairs(%r, %r) is wrong" % (nums, tgt))
    if list(pairs.repeated_items(list(nums))) != ref_rep(nums): fail("repeated_items(%r) is wrong" % (nums,))
if list(pairs.repeated_items(["b", "a", "b", "c", "a"])) != ["b", "a"]: fail("repeated_items on strings")
big = [rnd.randrange(-1000, 1000) for _ in range(200000)]
t = time.time(); pairs.count_pairs(big, 10); pairs.repeated_items(big); dt = time.time() - t
if dt > 4.0: fail("still too slow: %.1f s for 200k elements" % dt)
'''))

# ---------------------------------------------------------------- H2. expression evaluator without eval
hard(id="hard_expression_parser", category="hard",
     prompt="Create calc.py with a function evaluate(expr: str) -> float that evaluates arithmetic expressions. "
            "Supported: decimal numbers (3, 3.14, .5), binary + - * /, the power operator ^ (right-associative, "
            "binds tighter than unary minus, so -2^2 is -4), unary plus and minus (may repeat: --3 is 3), "
            "parentheses, arbitrary whitespace. Malformed input (empty string, unbalanced parentheses, missing "
            "operands, two numbers in a row, unknown characters) must raise ValueError; division by zero must "
            "raise ZeroDivisionError. You must write the parser yourself: do not use eval, exec, compile or the "
            "ast module.",
     files={"README.md": "Implement calc.py as described in the task.\n"},
     check=check(r'''
src = read("calc.py")
for bad in ("eval(", "exec(", "compile(", "import ast", "from ast"):
    if bad in src: fail("calc.py uses forbidden construct: " + bad)
sys.path.insert(0, ".")
try:
    from calc import evaluate
except Exception as e:
    fail("cannot import: %r" % e)
good = {"1+2*3": 7, "(1+2)*3": 9, "2^3^2": 512, "-2^2": -4, "2*-3": -6, " 10 / 4 ": 2.5, "1.5+.5": 2.0,
        "--3": 3, "2*(3+(4-1))^2": 72, "7": 7, "-(2+3)*2": -10, "8/2/2": 2, "2^-1": 0.5, "+4-+1": 3,
        "((((1))))": 1, "10-2-3": 5, "3*(2+1)/(4-1)": 3, "2^0.5*2^0.5": 2.0000000000000004}
for k, v in good.items():
    try:
        got = evaluate(k)
    except Exception as e:
        fail("evaluate(%r) raised %r" % (k, e))
    if abs(float(got) - v) > 1e-9: fail("evaluate(%r) = %r, expected %r" % (k, got, v))
for k in ("", "   ", "1+", "(1+2", "1+2)", "1 2", "abc", "2**3", "()", "1+*2", "3.4.5", "2 ^"):
    try:
        got = evaluate(k)
    except ValueError:
        continue
    except Exception as e:
        fail("evaluate(%r) raised %r instead of ValueError" % (k, e))
    fail("evaluate(%r) returned %r instead of raising ValueError" % (k, got))
for k in ("1/0", "5/(2-2)"):
    try:
        evaluate(k)
    except ZeroDivisionError:
        continue
    except Exception as e:
        fail("evaluate(%r) raised %r instead of ZeroDivisionError" % (k, e))
    fail("evaluate(%r) did not raise" % k)
'''))

# ---------------------------------------------------------------- H3. key-value store with nested transactions
KV_SPEC = '''# Store

Implement class `Store` in `store.py`. It has one public method, `execute(command: str) -> str`.
Commands are case-sensitive words separated by single spaces; keys and values contain no spaces.

| Command | Result |
|---|---|
| `SET key value` | stores the value, returns `OK` |
| `GET key` | returns the value, or `NULL` if the key is absent |
| `DELETE key` | removes the key if present, returns `OK` either way |
| `COUNT value` | returns the number of keys currently holding that value, as a decimal string |
| `BEGIN` | opens a transaction (transactions can be nested), returns `OK` |
| `ROLLBACK` | undoes everything since the most recent open `BEGIN` and closes it; `OK`, or `NO TRANSACTION` |
| `COMMIT` | makes all open transactions permanent and closes all of them; `OK`, or `NO TRANSACTION` |

Anything else (unknown command, wrong number of arguments) returns `ERROR` and changes nothing.
'''
hard(id="hard_transactional_store", category="hard",
     prompt="Read SPEC.md and implement it in store.py. The behaviour of nested transactions matters: a ROLLBACK "
            "only undoes the innermost open transaction, a COMMIT closes all of them.",
     files={"SPEC.md": KV_SPEC},
     check=check(r'''
sys.path.insert(0, ".")
try:
    from store import Store
except Exception as e:
    fail("cannot import Store: %r" % e)
def play(script):
    s = Store()
    for cmd, want in script:
        try:
            got = s.execute(cmd)
        except Exception as e:
            fail("%r raised %r" % (cmd, e))
        if got != want: fail("after %s: %r returned %r, expected %r" % ([c for c, _ in script[:script.index((cmd, want))]][-4:], cmd, got, want))
play([("GET a", "NULL"), ("SET a 1", "OK"), ("GET a", "1"), ("COUNT 1", "1"), ("SET b 1", "OK"), ("COUNT 1", "2"),
      ("DELETE a", "OK"), ("DELETE a", "OK"), ("COUNT 1", "1"), ("COUNT 9", "0"), ("ROLLBACK", "NO TRANSACTION"),
      ("COMMIT", "NO TRANSACTION")])
play([("SET a 1", "OK"), ("BEGIN", "OK"), ("SET a 2", "OK"), ("BEGIN", "OK"), ("SET a 3", "OK"), ("DELETE a", "OK"),
      ("GET a", "NULL"), ("ROLLBACK", "OK"), ("GET a", "2"), ("ROLLBACK", "OK"), ("GET a", "1"),
      ("ROLLBACK", "NO TRANSACTION"), ("GET a", "1")])
play([("BEGIN", "OK"), ("SET x 5", "OK"), ("BEGIN", "OK"), ("SET y 5", "OK"), ("COUNT 5", "2"), ("COMMIT", "OK"),
      ("ROLLBACK", "NO TRANSACTION"), ("GET x", "5"), ("GET y", "5"), ("COUNT 5", "2")])
play([("SET k v", "OK"), ("BEGIN", "OK"), ("DELETE k", "OK"), ("BEGIN", "OK"), ("SET k w", "OK"), ("ROLLBACK", "OK"),
      ("GET k", "NULL"), ("COMMIT", "OK"), ("GET k", "NULL"), ("COUNT v", "0")])
play([("FLY", "ERROR"), ("SET a", "ERROR"), ("GET", "ERROR"), ("set a 1", "ERROR"), ("SET a 1 2", "ERROR"),
      ("BEGIN now", "ERROR"), ("GET a", "NULL"), ("ROLLBACK", "NO TRANSACTION")])
'''))


# ---------------------------------------------------------------- H4. reconcile two messy exports
def make_recon():
    rnd = random.Random(42)
    import datetime
    base = datetime.date(2026, 2, 1)
    bank, ledger = [], []
    exp = {"matched": 0, "only_bank": [], "only_ledger": [], "amount_mismatch": [], "date_mismatch": []}
    kinds = ["ok"] * 44 + ["only_bank"] * 4 + ["only_ledger"] * 3 + ["amount"] * 3 + ["date"] * 2
    rnd.shuffle(kinds)
    for i, kind in enumerate(kinds):
        ref = "INV-%04d" % (1000 + i * 7)
        day = base + datetime.timedelta(days=rnd.randrange(0, 25))
        cents = rnd.randrange(500, 250000) * rnd.choice([1, 1, 1, -1])
        b_ref = rnd.choice([ref, ref.lower(), " " + ref + " ", ref.capitalize()])
        whole, frac = divmod(abs(cents), 100)
        amount = ("-" if cents < 0 else "") + "{:,}".format(whole).replace(",", " ") + ",%02d" % frac
        b_row = "%s;%s;%s;%s" % (day.strftime("%d.%m.%Y"), rnd.choice(["card", "transfer", "fee"]), amount, b_ref)
        l_day, l_cents = day + datetime.timedelta(days=rnd.choice([0, 0, 1, -1, 2, -2])), cents
        if kind == "amount":
            l_cents = cents + rnd.choice([-100, 1, 250, -5])
        if kind == "date":
            l_day = day + datetime.timedelta(days=rnd.choice([3, -4, 6]))
        l_row = "%s,%s,%d" % (l_day.isoformat(), rnd.choice([ref, ref.lower(), ref + "  "]), l_cents)
        if kind != "only_ledger":
            bank.append(b_row)
        if kind != "only_bank":
            ledger.append(l_row)
        key = {"ok": None, "only_bank": "only_bank", "only_ledger": "only_ledger", "amount": "amount_mismatch",
               "date": "date_mismatch"}[kind]
        if key:
            exp[key].append(ref)
        else:
            exp["matched"] += 1
    rnd.shuffle(bank)
    rnd.shuffle(ledger)
    for k in exp:
        if isinstance(exp[k], list):
            exp[k].sort()
    return ("date;type;amount;reference\n" + "\n".join(bank) + "\n",
            "date,reference,amount_cents\n" + "\n".join(ledger) + "\n", exp)


BANK_CSV, LEDGER_CSV, RECON_EXPECTED = make_recon()
RECON_RULES = '''# Reconciliation rules

`bank.csv` (semicolon-separated): date as DD.MM.YYYY, amount in units with a decimal comma and optional spaces as
thousands separators (for example `-1 234,50`), reference.
`ledger.csv` (comma-separated): date as YYYY-MM-DD, reference, amount in cents (integer).

References identify a record; compare them ignoring letter case and surrounding whitespace. Every reference occurs
at most once per file. Classify each reference into exactly one group:

1. `only_bank` / `only_ledger` - present in one file only.
2. `amount_mismatch` - present in both, amounts differ (compare in cents).
3. `date_mismatch` - present in both, amounts equal, dates more than 2 days apart.
4. matched - everything else.

Write `reconcile.json`:
`{"matched": <count>, "only_bank": [...], "only_ledger": [...], "amount_mismatch": [...], "date_mismatch": [...]}`
with references in upper case, each list sorted ascending.
'''
hard(id="hard_reconciliation", category="hard",
     prompt="Reconcile bank.csv against ledger.csv following RULES.md and write reconcile.json.",
     files={"bank.csv": BANK_CSV, "ledger.csv": LEDGER_CSV, "RULES.md": RECON_RULES},
     check=check(r'''
try:
    d = json.loads(read("reconcile.json"))
except Exception as e:
    fail("reconcile.json invalid: %r" % e)
want = @@EXPECTED@@
for k, v in want.items():
    if d.get(k) != v: fail("%s = %r, expected %r" % (k, d.get(k), v))
'''.replace("@@EXPECTED@@", json.dumps(RECON_EXPECTED))))


# ---------------------------------------------------------------- H5. trace an incident across service logs
def make_incident():
    rnd = random.Random(9)
    import datetime
    t0 = datetime.datetime(2026, 3, 12, 10, 0, 0)
    services = ["gateway", "orders", "payments", "inventory"]
    logs = {s: [] for s in services}
    failed, root, durations = set(), {}, {}
    for n in range(140):
        req = "%04x" % rnd.randrange(0x1000, 0xffff)
        if req in durations:
            continue
        start = t0 + datetime.timedelta(milliseconds=n * 730 + rnd.randrange(0, 400))
        events = [("gateway", 0, "INFO", "received POST /checkout")]
        cur = rnd.randrange(3, 30)
        culprit = rnd.choices([None, "orders", "payments", "inventory"], weights=[70, 8, 14, 8])[0]
        for s in ("orders", "inventory", "payments"):
            events.append((s, cur, "INFO", "started"))
            cur += rnd.randrange(5, 120)
            if culprit == s:
                events.append((s, cur, "ERROR", rnd.choice(["timeout talking to db", "upstream refused", "lock wait"])))
                cur += rnd.randrange(2, 20)
                if s == "inventory" and rnd.random() < 0.5:   # a later, secondary error in another service
                    events.append(("payments", cur + 3, "ERROR", "cancelled: dependency failed"))
                break
            if rnd.random() < 0.08:
                events.append((s, cur, "WARN", "slow response"))
            events.append((s, cur, "INFO", "done"))
            cur += rnd.randrange(1, 15)
        cur += rnd.randrange(1, 40)
        if culprit:
            events.append(("gateway", cur, "ERROR", "responded 502"))
            failed.add(req)
            root[culprit] = root.get(culprit, 0) + 1
        else:
            events.append(("gateway", cur, "INFO", "responded 200"))
        durations[req] = max(e[1] for e in events) - min(e[1] for e in events)
        for s, off, lvl, msg in events:
            ts = start + datetime.timedelta(milliseconds=off)
            logs[s].append((ts, "%sZ service=%s level=%s req=%s msg=\"%s\"" % (
                ts.strftime("%Y-%m-%dT%H:%M:%S.") + "%03d" % (ts.microsecond // 1000), s, lvl, req, msg)))
    files = {}
    for s in services:
        files["logs/%s.log" % s] = "\n".join(l for _, l in sorted(logs[s])) + "\n"
    worst = max(durations, key=lambda r: (durations[r], r))
    exp = {"failed_requests": len(failed), "root_cause_counts": dict(sorted(root.items())), "slowest_request": worst,
           "slowest_ms": durations[worst]}
    return files, exp


INCIDENT_FILES, INCIDENT_EXPECTED = make_incident()
hard(id="hard_incident_tracing", category="hard",
     prompt="logs/ holds one log file per service (gateway, orders, payments, inventory); a request is identified "
            "by its `req=` id across all files. Write incident.json with: `failed_requests` - the number of "
            "distinct requests for which the gateway logged level=ERROR; `root_cause_counts` - for those failed "
            "requests, an object mapping service name to the number of requests whose EARLIEST level=ERROR line "
            "(by timestamp, excluding the gateway) was logged by that service; `slowest_request` - the req id "
            "with the longest time between its first and last log line across all services; `slowest_ms` - "
            "that duration in milliseconds (integer).",
     files=INCIDENT_FILES,
     check=check(r'''
try:
    d = json.loads(read("incident.json"))
except Exception as e:
    fail("incident.json invalid: %r" % e)
want = @@EXPECTED@@
for k, v in want.items():
    if d.get(k) != v: fail("%s = %r, expected %r" % (k, d.get(k), v))
'''.replace("@@EXPECTED@@", json.dumps(INCIDENT_EXPECTED))))

# ---------------------------------------------------------------- H6. refactor under a behaviour lock
REPORT_PY = '''import json
import sys


def generate(data):
    out = []
    out.append("REPORT " + data["title"].upper())
    out.append("=" * (7 + len(data["title"])))
    tot = 0
    cnt = 0
    byc = {}
    worst = None
    for r in data["rows"]:
        if r.get("skip"):
            continue
        q = r["qty"]
        p = r["price"]
        d = r.get("discount", 0)
        if d > 50:
            d = 50
        line = q * p
        line = line - line * d / 100.0
        if r.get("express"):
            line = line + 4.5
        line = round(line + 1e-9, 2)
        tot = tot + line
        cnt = cnt + 1
        c = r.get("category", "misc")
        if c not in byc:
            byc[c] = [0, 0.0]
        byc[c][0] = byc[c][0] + 1
        byc[c][1] = byc[c][1] + line
        flag = ""
        if line > 500:
            flag = " !!"
        elif line < 5:
            flag = " ?"
        if worst is None or line < worst[1]:
            worst = (r["name"], line)
        nm = r["name"]
        if len(nm) > 14:
            nm = nm[:13] + "~"
        out.append("%-14s %4d x %8.2f -%2d%% = %10.2f%s" % (nm, q, p, d, line, flag))
    out.append("-" * 46)
    for c in sorted(byc):
        share = 0.0
        if tot > 0:
            share = byc[c][1] * 100.0 / tot
        out.append("  %-10s %3d items %10.2f (%5.1f%%)" % (c, byc[c][0], byc[c][1], share))
    out.append("-" * 46)
    out.append("TOTAL %d items %.2f" % (cnt, tot))
    if cnt > 0:
        out.append("AVERAGE %.2f" % (tot / cnt))
        out.append("SMALLEST %s %.2f" % (worst[0], worst[1]))
    else:
        out.append("NO DATA")
    if tot > 1000:
        out.append("NOTE: large order, manager approval required")
    return "\\n".join(out) + "\\n"


if __name__ == "__main__":
    with open(sys.argv[1], encoding="utf-8") as f:
        sys.stdout.write(generate(json.load(f)))
'''
REPORT_DATA = {"title": "March", "rows": [
    {"name": "bolt M8", "qty": 200, "price": 0.35, "category": "hardware"},
    {"name": "industrial motor unit", "qty": 2, "price": 349.0, "discount": 10, "category": "machines",
     "express": True},
    {"name": "label", "qty": 3, "price": 0.4},
    {"name": "old stock", "qty": 9, "price": 9.0, "skip": True},
    {"name": "gear set", "qty": 4, "price": 61.25, "discount": 70, "category": "hardware"},
]}
hard(id="hard_refactor_locked", category="hard",
     prompt="report.py contains one long function. Refactor the file so that it has at least 5 functions and no "
            "function is longer than 25 lines (counted from its `def` line to its last line), while the output "
            "of `python report.py <file.json>` stays byte-for-byte identical for every valid input - sample.json "
            "is one example, but the check uses other data too (empty lists, skipped rows, large discounts, long "
            "names). Keep the function `generate(data)` and the command-line behaviour.",
     files={"report.py": REPORT_PY, "sample.json": json.dumps(REPORT_DATA, indent=1) + "\n"},
     check=check(r'''
import ast, random
ORIGINAL = @@ORIGINAL@@
src = read("report.py")
try:
    tree = ast.parse(src)
except SyntaxError as e:
    fail("report.py does not parse: %r" % e)
funcs = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
if len(funcs) < 5: fail("only %d functions" % len(funcs))
for f in funcs:
    if f.end_lineno - f.lineno + 1 > 25: fail("function %s is %d lines long" % (f.name, f.end_lineno - f.lineno + 1))
ns = {"__name__": "original"}
exec(ORIGINAL, ns)
rnd = random.Random(4)
cases = [json.load(open("sample.json", encoding="utf-8")), {"title": "empty", "rows": []},
         {"title": "all skipped", "rows": [{"name": "x", "qty": 1, "price": 1, "skip": True}]}]
for i in range(40):
    rows = []
    for j in range(rnd.randrange(0, 9)):
        r = {"name": "".join(rnd.choice("abcdefgh ") for _ in range(rnd.randrange(3, 22))).strip() or "n",
             "qty": rnd.randrange(1, 400), "price": round(rnd.uniform(0.05, 420), 2)}
        if rnd.random() < 0.5: r["discount"] = rnd.choice([0, 5, 10, 50, 51, 70, 90])
        if rnd.random() < 0.6: r["category"] = rnd.choice(["hardware", "machines", "paper"])
        if rnd.random() < 0.3: r["express"] = True
        if rnd.random() < 0.15: r["skip"] = True
        rows.append(r)
    cases.append({"title": "case %d" % i, "rows": rows})
for n, data in enumerate(cases):
    want = ns["generate"](data)
    with open("_case.json", "w", encoding="utf-8") as f: json.dump(data, f)
    code, out, err = run([sys.executable, "report.py", "_case.json"])
    if code != 0: fail("report.py crashed on case %d: %s" % (n, err[-200:]))
    if out != want: fail("output differs on case %d (title %r)" % (n, data["title"]))
os.remove("_case.json")
'''.replace("@@ORIGINAL@@", repr(REPORT_PY))))
