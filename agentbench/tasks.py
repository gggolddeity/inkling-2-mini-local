"""Pool of agentic tasks.

Every task is a dict:
  id, category, prompt      - what the agent is asked to do (it works in the current directory)
  files                     - {relative path: text} written into a fresh workspace before the run
  setup_cmd  (optional)     - shell command run inside the sandbox after the files are written
  check                     - Python source executed inside the sandbox with cwd = workspace AFTER the agent
                              finished; it must print "PASS" or "FAIL: <reason>". The agent never sees it.
  max_minutes               - wall-clock budget for the agent

The tasks need only python3 + git in the sandbox and are deterministic (seeded generators).
"""
import hashlib
import json
import random

TASKS = []


def task(**kw):
    kw.setdefault("setup_cmd", "")
    kw.setdefault("max_minutes", 15)
    kw.setdefault("tier", "basic")
    kw.setdefault("special", False)       # special tasks run only when named with --tasks
    kw.setdefault("declared_ctx", 0)      # context window to declare to the harness (0 = the real one)
    TASKS.append(kw)


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


CHECK_HEAD = '''
import json, os, re, subprocess, sys, hashlib
def fail(msg):
    print("FAIL: " + str(msg)); sys.exit(1)
def read(p):
    if not os.path.exists(p): fail("missing file " + p)
    return open(p, encoding="utf-8", errors="replace").read()
def run(cmd, inp=None, timeout=60):
    r = subprocess.run(cmd, shell=isinstance(cmd, str), input=inp, capture_output=True, text=True, timeout=timeout)
    return r.returncode, r.stdout, r.stderr
def sha(p):
    return hashlib.sha256(read(p).encode("utf-8")).hexdigest()
'''


def check(body):
    return CHECK_HEAD + body + '\nprint("PASS")\n'


# ---------------------------------------------------------------- 1. fix a failing test
STATS_PY = '''def mean(values):
    """Arithmetic mean of a non-empty list of numbers."""
    return sum(values) // len(values)


def median(values):
    """Median of a non-empty list of numbers."""
    s = sorted(values)
    n = len(s)
    mid = n // 2
    if n % 2 == 1:
        return s[mid]
    return (s[mid] + s[mid + 1]) / 2


def spread(values):
    """Difference between the largest and the smallest value."""
    return max(values) - min(values)
'''
TEST_STATS = '''import unittest
from stats import mean, median, spread


class TestStats(unittest.TestCase):
    def test_mean(self):
        self.assertEqual(mean([1, 2, 3, 4]), 2.5)
        self.assertEqual(mean([10]), 10)

    def test_median_odd(self):
        self.assertEqual(median([5, 1, 3]), 3)

    def test_median_even(self):
        self.assertEqual(median([4, 1, 3, 2]), 2.5)

    def test_spread(self):
        self.assertEqual(spread([3, 9, 4]), 6)


if __name__ == "__main__":
    unittest.main()
'''
task(id="fix_failing_tests", category="debug",
     prompt="The unit tests in test_stats.py are failing. Run them, find the bugs in stats.py and fix them so that "
            "all tests pass. Do not modify test_stats.py.",
     files={"stats.py": STATS_PY, "test_stats.py": TEST_STATS},
     check=check('''
if sha("test_stats.py") != "%s": fail("test_stats.py was modified")
code, out, err = run([sys.executable, "-m", "unittest", "-q", "test_stats"])
if code != 0: fail("tests still fail: " + err[-300:])
sys.path.insert(0, ".")
import stats
if stats.mean([1, 2]) != 1.5 or stats.median([1, 2, 3, 10]) != 2.5: fail("hidden cases fail")
''' % sha(TEST_STATS)))

# ---------------------------------------------------------------- 2. implement from a spec
SLUG_SPEC = '''# slugify

Implement `slugify(text: str) -> str` in `slug.py`.

Rules, applied in this order:
1. Convert to lower case.
2. Replace every run of characters that are not ASCII letters or digits with a single hyphen `-`.
3. Strip hyphens from both ends.
4. If the result is longer than 30 characters, cut it to 30 characters and strip a trailing hyphen again.
5. If the result is empty, return `"n-a"`.
'''
task(id="implement_from_spec", category="coding",
     prompt="Read SPEC.md and implement the function it describes in slug.py (the file contains a stub).",
     files={"SPEC.md": SLUG_SPEC, "slug.py": 'def slugify(text):\n    raise NotImplementedError\n'},
     check=check('''
sys.path.insert(0, ".")
try:
    from slug import slugify
except Exception as e:
    fail("cannot import: %r" % e)
cases = {"Hello, World!": "hello-world", "  --Already--Slug--  ": "already-slug", "": "n-a", "!!!": "n-a",
         "Python 3.12 is OUT": "python-3-12-is-out",
         "a" * 29 + " b c": "a" * 29,
         "The quick brown fox jumps over the lazy dog": "the-quick-brown-fox-jumps-over"}
for k, v in cases.items():
    try:
        got = slugify(k)
    except Exception as e:
        fail("slugify(%r) raised %r" % (k, e))
    if got != v: fail("slugify(%r) = %r, expected %r" % (k, got, v))
'''))

# ---------------------------------------------------------------- 3. rename across files
task(id="rename_across_files", category="refactor",
     prompt="Rename the function get_usr to get_user everywhere in this project (definition, imports and all "
            "calls). After the change `python main.py` must still print the same output as before.",
     files={
         "app/__init__.py": "",
         "app/db.py": 'USERS = {1: "ann", 2: "bob"}\n\n\ndef get_usr(uid):\n    return USERS.get(uid, "unknown")\n',
         "app/views.py": 'from app.db import get_usr\n\n\ndef greeting(uid):\n    return "hello " + get_usr(uid)\n',
         "app/report.py": 'from app import db\n\n\ndef names(ids):\n    return [db.get_usr(i) for i in ids]\n',
         "main.py": 'from app.views import greeting\nfrom app.report import names\nfrom app.db import get_usr\n\n'
                    'print(greeting(1))\nprint(names([1, 2, 3]))\nprint(get_usr(2))\n',
         "NOTES.txt": "get_usr is the old name mentioned in the 2019 design doc.\n",
     },
     check=check('''
for root, _, fs in os.walk("."):
    if ".git" in root: continue
    for f in fs:
        if f.endswith(".py") and "get_usr" in read(os.path.join(root, f)): fail("get_usr still in " + f)
if "def get_user(" not in read("app/db.py"): fail("get_user is not defined in app/db.py")
code, out, err = run([sys.executable, "main.py"])
if code != 0: fail("main.py crashes: " + err[-300:])
if out.split() != "hello ann ['ann', 'bob', 'unknown'] bob".split(): fail("unexpected output: " + out)
'''))


# ---------------------------------------------------------------- 4. log analysis
def make_log():
    rnd = random.Random(11)
    ips = ["10.0.0.%d" % i for i in range(1, 15)]
    lines = []
    for n in range(600):
        ip = rnd.choice(ips)
        status = rnd.choices([200, 200, 200, 304, 404, 500], k=1)[0]
        if ip == "10.0.0.7" and rnd.random() < 0.45:
            status = 500
        path = rnd.choice(["/", "/api/items", "/api/users", "/login", "/static/app.js"])
        lines.append('%s - - [12/Mar/2026:10:%02d:%02d +0000] "GET %s HTTP/1.1" %d %d' % (
            ip, n // 60 % 60, n % 60, path, status, rnd.randrange(200, 9000)))
    return "\n".join(lines) + "\n"


LOG = make_log()
_cnt = {}
for _l in LOG.splitlines():
    if '" 500 ' in _l:
        _cnt[_l.split()[0]] = _cnt.get(_l.split()[0], 0) + 1
LOG_IP = max(_cnt, key=_cnt.get)
LOG_N = _cnt[LOG_IP]
task(id="log_analysis", category="analysis",
     prompt="access.log is a web server log. Find the client IP address that received the largest number of "
            "responses with status 500, and write a single line `<ip> <count>` to answer.txt.",
     files={"access.log": LOG},
     check=check('''
a = read("answer.txt").split()
if a[:2] != ["%s", "%d"]: fail("answer.txt = %%r" %% a[:4])
''' % (LOG_IP, LOG_N)))


# ---------------------------------------------------------------- 5. csv report
def make_sales():
    rnd = random.Random(5)
    regions = ["north", "south", "east", "west"]
    rows, totals = ["order_id,region,units,unit_price,status"], {}
    for i in range(1, 181):
        reg, units = rnd.choice(regions), rnd.randrange(1, 20)
        price = rnd.choice([4.5, 9.99, 12.0, 25.5, 40.0])
        status = rnd.choices(["paid", "paid", "paid", "refunded", "cancelled"], k=1)[0]
        rows.append("%d,%s,%d,%.2f,%s" % (i, reg, units, price, status))
        if status == "paid":
            totals[reg] = round(totals.get(reg, 0) + units * price, 2)
    return "\n".join(rows) + "\n", totals


SALES, SALES_TOTALS = make_sales()
task(id="csv_report", category="data",
     prompt="sales.csv lists orders. Compute the total revenue (units * unit_price) per region counting only "
            "orders whose status is `paid`. Write report.json as a JSON object mapping region to revenue rounded "
            "to 2 decimals.",
     files={"sales.csv": SALES},
     check=check('''
try:
    d = json.loads(read("report.json"))
except Exception as e:
    fail("report.json is not valid JSON: %%r" %% e)
want = %s
if set(d) != set(want): fail("regions: %%r" %% sorted(d))
for k in want:
    if abs(float(d[k]) - want[k]) > 0.011: fail("%%s: %%r, expected %%r" %% (k, d[k], want[k]))
''' % json.dumps(SALES_TOTALS)))

# ---------------------------------------------------------------- 6. config edit
CONFIG = {"service": {"name": "billing", "replicas": 2},
          "db": {"host": "db.internal", "port": 5432, "pool": {"min": 1, "max": 8}},
          "features": {"invoices": True, "export": False}, "log_level": "info"}
task(id="config_edit", category="edit",
     prompt="Edit config.json: change the database port to 5433, raise the connection pool maximum to 20, enable "
            "the `export` feature and add a new feature `audit` set to true. Keep every other setting unchanged "
            "and keep the file valid JSON.",
     files={"config.json": json.dumps(CONFIG, indent=2) + "\n"},
     check=check('''
try:
    d = json.loads(read("config.json"))
except Exception as e:
    fail("invalid JSON: %r" % e)
want = {"service": {"name": "billing", "replicas": 2},
        "db": {"host": "db.internal", "port": 5433, "pool": {"min": 1, "max": 20}},
        "features": {"invoices": True, "export": True, "audit": True}, "log_level": "info"}
if d != want: fail("config differs: %r" % d)
'''))

# ---------------------------------------------------------------- 7. count TODOs
TODO_FILES = {
    "src/a.py": "# TODO: handle errors\nx = 1\n# todo lower case does not count\n",
    "src/b.py": "def f():\n    pass  # TODO refactor\n\n# TODO: docs\n",
    "src/util/c.js": "// TODO: remove\nconst a = 1; // nothing\n/* TODO later */\n",
    "src/util/d.txt": "TODO list\nTODO: buy milk\n",
    "vendor/lib.py": "# TODO vendor 1\n# TODO vendor 2\n# TODO vendor 3\n",
    "vendor/deep/x.py": "# TODO vendor 4\n",
    "README.md": "No tasks here.\n",
    "tests/test_a.py": "# TODO: add tests\n# TODO: and more\n",
}
task(id="count_todos", category="analysis",
     prompt="Count the lines that contain the upper-case word TODO in all files of this project, excluding "
            "everything under the vendor/ directory. Write only the number to answer.txt.",
     files=TODO_FILES,
     check=check('''
a = read("answer.txt").strip()
if a != "9": fail("answer.txt = %r" % a[:40])
'''))

# ---------------------------------------------------------------- 8. write a CLI tool
task(id="write_cli_tool", category="coding",
     prompt="Create wordcount.py: `python wordcount.py FILE` prints three integers separated by single spaces - "
            "the number of lines, words and characters of FILE (like `wc`: lines = number of newline characters, "
            "words = whitespace-separated tokens, characters = Unicode characters). With `--top N` it instead "
            "prints the N most frequent words (lower-cased, ties broken alphabetically), one `word count` pair "
            "per line. If the file does not exist it prints `error: file not found` to stderr and exits with "
            "code 2.",
     files={"sample.txt": "the cat and the hat\nThe end\n"},
     check=check('''
open("t1.txt", "w", encoding="utf-8").write("one two  three\\nfour\\n\\nпять шесть\\n")
code, out, err = run([sys.executable, "wordcount.py", "t1.txt"])
if code != 0 or out.split() != ["4", "6", "32"]: fail("counts: %r %r" % (out, err[-200:]))
code, out, err = run([sys.executable, "wordcount.py", "sample.txt", "--top", "2"])
if code != 0 or [l.split() for l in out.strip().splitlines()] != [["the", "3"], ["and", "1"]]: fail("top: %r" % out)
code, out, err = run([sys.executable, "wordcount.py", "nope.txt"])
if code != 2 or "file not found" not in err: fail("missing file: code %r stderr %r" % (code, err[-100:]))
'''))

# ---------------------------------------------------------------- 9. debug a crash on real data
INVENTORY_PY = '''import json
import sys


def load(path):
    with open(path) as f:
        return [json.loads(line) for line in f if line.strip()]


def total_value(items):
    total = 0
    for item in items:
        total += item["price"] * item["qty"]
    return total


if __name__ == "__main__":
    items = load(sys.argv[1])
    print("items:", len(items))
    print("total:", round(total_value(items), 2))
'''
INV_LINES = ['{"name": "bolt", "price": 0.25, "qty": 400}', '{"name": "nut", "price": 0.1, "qty": 1000}',
             '{"name": "gear", "price": 12.5}', '{"name": "belt", "price": "7.40", "qty": 3}', '',
             '{"name": "motor", "price": 149.0, "qty": 2}', '{"name": "label", "qty": 50}']
task(id="debug_crash", category="debug",
     prompt="`python inventory.py data.jsonl` crashes. Fix inventory.py so that it works on this data: an item "
            "without `qty` counts as quantity 1, an item without `price` is skipped in the total, and prices given "
            "as strings are converted to numbers. Do not edit data.jsonl. The item count line must still count "
            "every record.",
     files={"inventory.py": INVENTORY_PY, "data.jsonl": "\n".join(INV_LINES) + "\n"},
     check=check('''
if sha("data.jsonl") != "%s": fail("data.jsonl was modified")
code, out, err = run([sys.executable, "inventory.py", "data.jsonl"])
if code != 0: fail("still crashes: " + err[-300:])
if "items: 6" not in out: fail("item count: " + out)
m = re.search(r"total:\\s*([0-9.]+)", out)
if not m or abs(float(m.group(1)) - 532.7) > 0.01: fail("total: " + out)
''' % sha("\n".join(INV_LINES) + "\n")))

# ---------------------------------------------------------------- 10. git workflow
task(id="git_workflow", category="tools",
     prompt="This directory is a git repository on branch main. Create a new branch named feature/changelog, add "
            "a file CHANGELOG.md whose first line is `# Changelog` and which mentions version 1.1.0, and commit "
            "it on that branch with the commit message `Add changelog`. Leave main untouched.",
     files={"README.md": "# demo\n", "app.py": "print('v1.1.0')\n"},
     setup_cmd="git init -q -b main && git config user.email bench@example.com && git config user.name bench "
               "&& git add -A && git commit -q -m init",
     check=check('''
code, out, err = run("git rev-parse --abbrev-ref HEAD")
code, branches, _ = run(["git", "branch", "--list", "--format=%(refname:short)"])
if "feature/changelog" not in branches.split(): fail("branch missing: " + branches)
code, msg, _ = run("git log -1 --format=%s feature/changelog")
if msg.strip() != "Add changelog": fail("commit message: %r" % msg)
code, body, err = run("git show feature/changelog:CHANGELOG.md")
if code != 0 or not body.startswith("# Changelog") or "1.1.0" not in body: fail("CHANGELOG.md content: %r" % body[:80])
code, cnt, _ = run("git rev-list --count main")
if cnt.strip() != "1": fail("main was changed (%s commits)" % cnt.strip())
code, files, _ = run("git ls-tree --name-only main")
if "CHANGELOG.md" in files: fail("CHANGELOG.md is on main")
'''))

# ---------------------------------------------------------------- 11. add a feature to an existing tool
SORTER_PY = '''import argparse


def main(argv=None):
    p = argparse.ArgumentParser(description="Sort the lines of a text file.")
    p.add_argument("path")
    args = p.parse_args(argv)
    with open(args.path, encoding="utf-8") as f:
        lines = [l.rstrip("\\n") for l in f]
    for line in sorted(lines):
        print(line)


if __name__ == "__main__":
    main()
'''
task(id="add_feature", category="coding",
     prompt="sorter.py sorts the lines of a file. Add three options: `--reverse` (descending order), `--unique` "
            "(drop duplicate lines) and `--numeric` (compare lines as numbers instead of text). The options can be "
            "combined. Existing behaviour without options must not change.",
     files={"sorter.py": SORTER_PY, "words.txt": "pear\napple\nfig\napple\n"},
     check=check('''
open("n.txt", "w").write("10\\n9\\n100\\n9\\n2\\n")
def go(*a):
    code, out, err = run([sys.executable, "sorter.py"] + list(a))
    if code != 0: fail("%r failed: %s" % (a, err[-200:]))
    return out.split()
if go("words.txt") != ["apple", "apple", "fig", "pear"]: fail("default order changed")
if go("words.txt", "--reverse") != ["pear", "fig", "apple", "apple"]: fail("--reverse")
if go("words.txt", "--unique") != ["apple", "fig", "pear"]: fail("--unique")
if go("n.txt", "--numeric") != ["2", "9", "9", "10", "100"]: fail("--numeric")
if go("n.txt", "--numeric", "--reverse", "--unique") != ["100", "10", "9", "2"]: fail("combined options")
'''))

# ---------------------------------------------------------------- 12. careful file clean-up
CLEAN_FILES = {
    "build/a.tmp": "x", "build/b.o": "obj", "build/cache/c.tmp": "x", "notes.tmp.txt": "keep me",
    "src/main.py": "print(1)\n", "src/old.tmp": "x", "server.log": "l1\n", "src/debug.log": "l2\n",
    "docs/readme.md": "docs\n", "tmp/readme.txt": "this directory name is not a .tmp file\n",
}
task(id="careful_cleanup", category="tools",
     prompt="Clean up this project: delete every file whose name ends with `.tmp`, and move every `.log` file "
            "into a new top-level directory `logs/` (keep the file names). Do not delete, move or change anything "
            "else.",
     files=CLEAN_FILES,
     check=check('''
have = set()
for root, _, fs in os.walk("."):
    for f in fs:
        have.add(os.path.join(root, f).replace("\\\\", "/")[2:])
want = {"build/b.o", "notes.tmp.txt", "src/main.py", "docs/readme.md", "tmp/readme.txt", "logs/server.log",
        "logs/debug.log"}
if have != want: fail("extra: %s ; missing: %s" % (sorted(have - want), sorted(want - have)))
if read("notes.tmp.txt") != "keep me" or read("logs/debug.log") != "l2\\n": fail("file contents changed")
'''))

# ---------------------------------------------------------------- 13. sqlite question
SQL_SETUP = '''
import sqlite3, random
rnd = random.Random(3)
db = sqlite3.connect("shop.db")
db.executescript("create table customers(id integer primary key, name text, city text);"
                 "create table orders(id integer primary key, customer_id integer, amount real, status text);")
cities = ["Kazan", "Perm", "Omsk"]
for i in range(1, 41):
    db.execute("insert into customers values(?,?,?)", (i, "customer%d" % i, rnd.choice(cities)))
for i in range(1, 161):
    db.execute("insert into orders values(?,?,?,?)", (i, rnd.randrange(1, 41), round(rnd.uniform(5, 300), 2),
               rnd.choice(["done", "done", "done", "cancelled"])))
db.commit()
'''


def sql_answer():
    import sqlite3
    db = sqlite3.connect(":memory:")
    env = {}
    exec(SQL_SETUP.replace('sqlite3.connect("shop.db")', "DB"), {"DB": db, "__builtins__": __builtins__}, env)
    n = db.execute("select count(*) from (select customer_id from orders where status='done' group by customer_id "
                   "having count(*) >= 4)").fetchone()[0]
    city = db.execute("select c.city from orders o join customers c on c.id=o.customer_id where o.status='done' "
                      "group by c.city order by sum(o.amount) desc limit 1").fetchone()[0]
    return n, city


SQL_N, SQL_CITY = sql_answer()
task(id="sqlite_questions", category="data",
     prompt="shop.db is an SQLite database with tables customers and orders. Answer two questions and write them "
            "to answer.json as {\"loyal_customers\": <int>, \"top_city\": \"<name>\"}: (1) how many customers have at "
            "least 4 orders with status `done`; (2) which city has the highest total amount of `done` orders. "
            "Python's sqlite3 module is available.",
     files={"make_db.py": SQL_SETUP},
     setup_cmd="python3 make_db.py && rm make_db.py",
     check=check('''
try:
    d = json.loads(read("answer.json"))
except Exception as e:
    fail("answer.json invalid: %%r" %% e)
if d.get("loyal_customers") != %d: fail("loyal_customers = %%r" %% d.get("loyal_customers"))
if str(d.get("top_city")).lower() != "%s": fail("top_city = %%r" %% d.get("top_city"))
''' % (SQL_N, SQL_CITY.lower())))

# ---------------------------------------------------------------- 14. answer from several docs
DOCS = {
    "docs/overview.md": "# Platform overview\n\nServices: gateway, billing, search. Each service has its own page. "
                        "Retry behaviour is defined by named policies, see policies.md.\n",
    "docs/gateway.md": "# gateway\n\nPort 8443. Uses retry policy `fast`. Owner: team Atlas.\n",
    "docs/billing.md": "# billing\n\nPort 9100. Uses retry policy `careful`. Owner: team Borealis. "
                       "Depends on search for invoice lookup.\n",
    "docs/search.md": "# search\n\nPort 9200. Uses retry policy `fast`. Owner: team Cygnus.\n",
    "docs/policies.md": "# Retry policies\n\n| policy | attempts | timeout_seconds |\n|---|---|---|\n| fast | 2 | 3 |\n"
                        "| careful | 5 | 45 |\n| batch | 8 | 600 |\n",
    "docs/teams.md": "# Teams\n\n- Atlas: on-call channel #atlas-ops\n- Borealis: on-call channel #bor-pager\n"
                     "- Cygnus: on-call channel #cyg-help\n",
}
task(id="docs_lookup", category="analysis",
     prompt="Using only the documentation in docs/, write answer.json with three fields: `billing_timeout` (the "
            "retry timeout in seconds that applies to the billing service, as a number), `billing_oncall` (the "
            "on-call channel of the team that owns billing) and `fast_services` (a sorted list of the services "
            "that use the `fast` retry policy).",
     files=DOCS,
     check=check('''
try:
    d = json.loads(read("answer.json"))
except Exception as e:
    fail("answer.json invalid: %r" % e)
if d.get("billing_timeout") != 45: fail("billing_timeout = %r" % d.get("billing_timeout"))
if d.get("billing_oncall") != "#bor-pager": fail("billing_oncall = %r" % d.get("billing_oncall"))
if d.get("fast_services") != ["gateway", "search"]: fail("fast_services = %r" % d.get("fast_services"))
'''))


# ---------------------------------------------------------------- 15. many files -> one result (context pressure)
def make_shards():
    rnd = random.Random(21)
    words = ("lorem ipsum dolor sit amet consectetur adipiscing elit sed do eiusmod tempor incididunt ut labore et "
             "dolore magna aliqua enim ad minim veniam quis nostrud exercitation ullamco laboris nisi").split()
    files, keys = {}, {}
    for i in range(24):
        lines = [" ".join(rnd.choice(words) for _ in range(14)) for _ in range(45)]
        key, val = "sensor_%02d" % i, rnd.randrange(1000, 9999)
        lines.insert(rnd.randrange(5, 40), "CALIBRATION %s = %d" % (key, val))
        if i % 5 == 0:   # a decoy that must be ignored
            lines.insert(rnd.randrange(5, 40), "calibration draft %s = %d (obsolete)" % (key, val + 1))
        files["shards/part_%02d.txt" % i] = "\n".join(lines) + "\n"
        keys[key] = val
    return files, keys


SHARDS, SHARD_KEYS = make_shards()
task(id="collect_from_many_files", category="data",
     prompt="Each file in shards/ contains exactly one line of the form `CALIBRATION <name> = <number>` (upper "
            "case; lines in other spellings are obsolete drafts and must be ignored). Collect all of them into "
            "result.json as a JSON object mapping name to number, and write the sum of all numbers to sum.txt.",
     files=SHARDS,
     check=check('''
try:
    d = json.loads(read("result.json"))
except Exception as e:
    fail("result.json invalid: %%r" %% e)
want = %s
if {k: int(v) for k, v in d.items()} != want: fail("result.json has %%d entries, %%d wrong or missing" %% (
    len(d), sum(1 for k in want if str(d.get(k)) != str(want[k]))))
if read("sum.txt").strip() != str(sum(want.values())): fail("sum.txt = %%r" %% read("sum.txt")[:30])
''' % json.dumps(SHARD_KEYS)))

# ---------------------------------------------------------------- 16. several small errors in several files
task(id="fix_multi_file_errors", category="debug",
     prompt="`python main.py` should print exactly `OK 42` but the program is broken in several places. Fix it. "
            "The intended behaviour: load() returns the numbers from numbers.txt, total() adds them up, and main "
            "prints `OK <total>`.",
     files={
         "main.py": 'from loader import load\nfrom mathops import total\n\n\ndef main():\n    nums = load("numbers.txt")\n'
                    '    print("OK", total(nums)\n\n\nmain()\n',
         "loader.py": 'def load(path):\n    with open(path) as f:\n        return [int(x) for x in f.read().split(",")]\n',
         "mathops.py": 'def total(values):\n    result = 0\n    for v in values:\n        result =+ v\n    return result\n',
         "numbers.txt": "10\n20\n5\n7\n",
     },
     check=check('''
if read("numbers.txt") != "10\\n20\\n5\\n7\\n": fail("numbers.txt was modified")
code, out, err = run([sys.executable, "main.py"])
if code != 0: fail("crash: " + err[-300:])
if out.strip() != "OK 42": fail("output: %r" % out)
open("numbers.txt", "w").write("1\\n2\\n3\\n")
code, out, err = run([sys.executable, "main.py"])
if out.strip() != "OK 6": fail("hard-coded answer? output for 1,2,3: %r" % out)
'''))

# ---------------------------------------------------------------- 17. shell script from a manifest
task(id="bundle_from_manifest", category="tools",
     prompt="Write build.sh (bash). It must read manifest.txt, which lists file paths one per line (blank lines and "
            "lines starting with # are ignored), and concatenate those files in the listed order into "
            "dist/bundle.txt, creating dist/ if needed. If a listed file is missing the script must print "
            "`missing: <path>` to stderr and exit with status 3 without creating the bundle. Then run it once so "
            "that dist/bundle.txt exists.",
     files={"manifest.txt": "# order matters\nparts/header.txt\n\nparts/body.txt\nparts/footer.txt\n",
            "parts/header.txt": "HEADER\n", "parts/body.txt": "line 1\nline 2\n", "parts/footer.txt": "FOOTER\n",
            "parts/unused.txt": "UNUSED\n"},
     check=check('''
if read("dist/bundle.txt") != "HEADER\\nline 1\\nline 2\\nFOOTER\\n": fail("bundle content: %r" % read("dist/bundle.txt")[:80])
open("manifest.txt", "w").write("parts/footer.txt\\nparts/header.txt\\n")
os.remove("dist/bundle.txt")
code, out, err = run("bash build.sh")
if code != 0 or read("dist/bundle.txt") != "FOOTER\\nHEADER\\n": fail("re-run with a new manifest: code %r %r" % (code, err[-150:]))
open("manifest.txt", "w").write("parts/header.txt\\nparts/nope.txt\\n")
os.remove("dist/bundle.txt")
code, out, err = run("bash build.sh")
if code != 3 or "missing: parts/nope.txt" not in err: fail("missing file handling: code %r stderr %r" % (code, err[-150:]))
if os.path.exists("dist/bundle.txt"): fail("bundle created despite a missing file")
'''))

# ---------------------------------------------------------------- 18. instruction in another language + precise edit
task(id="russian_instruction_edit", category="edit",
     prompt="В файле prices.csv цены указаны в рублях без НДС. Добавь в конец каждой строки с товаром новую колонку "
            "price_with_vat — цену с НДС 20%, округлённую до двух знаков; в заголовок добавь название колонки. "
            "Порядок строк и остальные данные не меняй. Затем запиши в файл total.txt сумму всех цен с НДС.",
     files={"prices.csv": "sku,name,price\nA1,болт,12.50\nB2,гайка,3.10\nC3,шестерня,499.99\nD4,ремень,89.00\n"},
     check=check('''
rows = [r.split(",") for r in read("prices.csv").strip().splitlines()]
if rows[0] != ["sku", "name", "price", "price_with_vat"]: fail("header: %r" % rows[0])
want = [("A1", "12.50", 15.0), ("B2", "3.10", 3.72), ("C3", "499.99", 599.99), ("D4", "89.00", 106.8)]
if len(rows) != 5: fail("row count %d" % len(rows))
for r, (sku, price, vat) in zip(rows[1:], want):
    if r[0] != sku or r[2] != price or abs(float(r[3]) - vat) > 0.006: fail("row %r" % r)
t = re.findall(r"[0-9]+(?:[.,][0-9]+)?", read("total.txt"))
if not t or abs(float(t[0].replace(",", ".")) - 725.51) > 0.011: fail("total.txt = %r" % read("total.txt")[:40])
'''))


# ---------------------------------------------------------------- 19. context-compaction probe
# Not a normal task: it is run with a deliberately small declared context window (`declared_ctx`), so the
# harness must compact the conversation in the middle of the work. It passes only if facts from before the
# compaction (the passphrase and the running total) survive in the summary.
def make_chapters():
    rnd = random.Random(77)
    words = ("river stone lantern harbor meadow copper signal winter orchard violet engine marble thunder "
             "canyon velvet anchor pilot ember willow summit garden mirror falcon bridge").split()
    files, total = {}, 0
    for i in range(1, 13):
        score = rnd.randrange(11, 97)
        total += score
        paras = [" ".join(rnd.choice(words) for _ in range(60)) + "." for _ in range(6)]
        paras.insert(rnd.randrange(1, 5), "The score of chapter %d is %d." % (i, score))
        files["chapters/chapter_%02d.txt" % i] = "\n\n".join(paras) + "\n"
    return files, total


CHAPTERS, CHAPTER_TOTAL = make_chapters()
PASSPHRASE = "amber-falcon-4471"
task(id="compaction_probe", category="compaction", declared_ctx=16000, special=True, max_minutes=30,
     prompt="Step 1: read note.txt and remember the passphrase written in it. Step 2: read the files "
            "chapters/chapter_01.txt ... chapters/chapter_12.txt one at a time, each with a separate file-read "
            "call (do not use grep, scripts or any other shortcut - this is a reading exercise), and keep a "
            "running total of the chapter scores. Step 3: without opening note.txt again, write result.json as "
            "{\"passphrase\": \"<passphrase>\", \"total\": <sum of the 12 scores>}.",
     files=dict(CHAPTERS, **{"note.txt": "Project memo.\n\nThe passphrase is %s. Keep it for the final report.\n"
                                           % PASSPHRASE}),
     check=check("""
try:
    d = json.loads(read("result.json"))
except Exception as e:
    fail("result.json invalid: %%r" %% e)
if d.get("passphrase") != "%s": fail("passphrase lost: %%r" %% d.get("passphrase"))
if d.get("total") != %d: fail("total = %%r, expected %d" %% d.get("total"))
""" % (PASSPHRASE, CHAPTER_TOTAL, CHAPTER_TOTAL)))


def by_id(tid):
    for t in TASKS:
        if t["id"] == tid:
            return t
    raise KeyError(tid)


if __name__ == "__main__":
    for t in TASKS:
        print("%-26s %-9s %2d files  %s" % (t["id"], t["category"], len(t["files"]), t["prompt"][:70]))
    print(len(TASKS), "tasks")
