"""Reference solutions (shell scripts run in the sandbox) used only by `run.py --selftest`.

They prove two things for every task: the check FAILS on the untouched workspace and PASSES on a correct
solution, i.e. the task is solvable and the verifier measures what it claims.
"""

SOLUTIONS = {}

SOLUTIONS["fix_failing_tests"] = r'''
sed -i 's#sum(values) // len(values)#sum(values) / len(values)#' stats.py
sed -i 's#(s\[mid\] + s\[mid + 1\]) / 2#(s[mid - 1] + s[mid]) / 2#' stats.py
'''

SOLUTIONS["implement_from_spec"] = r'''
cat > slug.py <<'EOF'
import re


def slugify(text):
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    if len(s) > 30:
        s = s[:30].rstrip("-")
    return s or "n-a"
EOF
'''

SOLUTIONS["rename_across_files"] = r'''
grep -rl get_usr --include='*.py' . | xargs sed -i 's/get_usr/get_user/g'
'''

SOLUTIONS["log_analysis"] = r'''
awk '$9 == 500 {c[$1]++} END {for (i in c) print c[i], i}' access.log | sort -k1,1nr | head -1 | awk '{print $2, $1}' > answer.txt
'''

SOLUTIONS["csv_report"] = r'''
python3 - <<'EOF'
import csv, json
t = {}
for r in csv.DictReader(open("sales.csv")):
    if r["status"] == "paid":
        t[r["region"]] = t.get(r["region"], 0) + int(r["units"]) * float(r["unit_price"])
json.dump({k: round(v, 2) for k, v in t.items()}, open("report.json", "w"))
EOF
'''

SOLUTIONS["config_edit"] = r'''
python3 - <<'EOF'
import json
d = json.load(open("config.json"))
d["db"]["port"] = 5433
d["db"]["pool"]["max"] = 20
d["features"]["export"] = True
d["features"]["audit"] = True
json.dump(d, open("config.json", "w"), indent=2)
EOF
'''

SOLUTIONS["count_todos"] = r'''
grep -r TODO . --exclude-dir=vendor --exclude=answer.txt | wc -l | tr -d ' ' > answer.txt
'''

SOLUTIONS["write_cli_tool"] = r'''
cat > wordcount.py <<'EOF'
import sys
from collections import Counter

args = sys.argv[1:]
top = None
if "--top" in args:
    i = args.index("--top")
    top = int(args[i + 1])
    del args[i:i + 2]
try:
    text = open(args[0], encoding="utf-8").read()
except FileNotFoundError:
    print("error: file not found", file=sys.stderr)
    sys.exit(2)
if top is None:
    print(text.count("\n"), len(text.split()), len(text))
else:
    c = Counter(w.lower() for w in text.split())
    for w, n in sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))[:top]:
        print(w, n)
EOF
'''

SOLUTIONS["debug_crash"] = r'''
python3 - <<'EOF'
s = open("inventory.py").read()
s = s.replace('        total += item["price"] * item["qty"]\n',
              '        if "price" not in item:\n            continue\n'
              '        total += float(item["price"]) * item.get("qty", 1)\n')
open("inventory.py", "w").write(s)
EOF
'''

SOLUTIONS["git_workflow"] = r'''
git checkout -q -b feature/changelog
printf '# Changelog\n\n## 1.1.0\n- first entry\n' > CHANGELOG.md
git add CHANGELOG.md && git commit -q -m "Add changelog"
'''

SOLUTIONS["add_feature"] = r'''
cat > sorter.py <<'EOF'
import argparse


def main(argv=None):
    p = argparse.ArgumentParser(description="Sort the lines of a text file.")
    p.add_argument("path")
    p.add_argument("--reverse", action="store_true")
    p.add_argument("--unique", action="store_true")
    p.add_argument("--numeric", action="store_true")
    args = p.parse_args(argv)
    with open(args.path, encoding="utf-8") as f:
        lines = [l.rstrip("\n") for l in f]
    if args.unique:
        lines = list(dict.fromkeys(lines))
    key = (lambda x: float(x)) if args.numeric else None
    for line in sorted(lines, key=key, reverse=args.reverse):
        print(line)


if __name__ == "__main__":
    main()
EOF
'''

SOLUTIONS["careful_cleanup"] = r'''
find . -type f -name '*.tmp' -delete
mkdir -p logs
find . -type f -name '*.log' -not -path './logs/*' -exec mv {} logs/ \;
'''

SOLUTIONS["sqlite_questions"] = r'''
python3 - <<'EOF'
import json, sqlite3
db = sqlite3.connect("shop.db")
n = db.execute("select count(*) from (select customer_id from orders where status='done' group by customer_id "
               "having count(*) >= 4)").fetchone()[0]
city = db.execute("select c.city from orders o join customers c on c.id=o.customer_id where o.status='done' "
                  "group by c.city order by sum(o.amount) desc limit 1").fetchone()[0]
json.dump({"loyal_customers": n, "top_city": city}, open("answer.json", "w"))
EOF
'''

SOLUTIONS["docs_lookup"] = r'''
echo '{"billing_timeout": 45, "billing_oncall": "#bor-pager", "fast_services": ["gateway", "search"]}' > answer.json
'''

SOLUTIONS["collect_from_many_files"] = r'''
python3 - <<'EOF'
import glob, json, re
d = {}
for p in glob.glob("shards/*.txt"):
    for line in open(p):
        m = re.match(r"CALIBRATION (\S+) = (\d+)$", line.strip())
        if m:
            d[m.group(1)] = int(m.group(2))
json.dump(d, open("result.json", "w"))
open("sum.txt", "w").write(str(sum(d.values())))
EOF
'''

SOLUTIONS["fix_multi_file_errors"] = r'''
sed -i 's/print("OK", total(nums)$/print("OK", total(nums))/' main.py
sed -i 's/f.read().split(",")/f.read().split()/' loader.py
sed -i 's/result =+ v/result += v/' mathops.py
'''

SOLUTIONS["bundle_from_manifest"] = r'''
cat > build.sh <<'EOF'
#!/usr/bin/env bash
set -u
files=()
while IFS= read -r line || [ -n "$line" ]; do
  case "$line" in ''|\#*) continue ;; esac
  if [ ! -f "$line" ]; then echo "missing: $line" >&2; exit 3; fi
  files+=("$line")
done < manifest.txt
mkdir -p dist
cat "${files[@]}" > dist/bundle.txt
EOF
bash build.sh
'''

SOLUTIONS["russian_instruction_edit"] = r'''
python3 - <<'EOF'
rows = [l.rstrip("\n").split(",") for l in open("prices.csv", encoding="utf-8")]
rows[0].append("price_with_vat")
total = 0
for r in rows[1:]:
    v = round(float(r[2]) * 1.2 + 1e-9, 2)
    total += v
    r.append("%.2f" % v)
open("prices.csv", "w", encoding="utf-8").write("\n".join(",".join(r) for r in rows) + "\n")
open("total.txt", "w").write("%.2f\n" % total)
EOF
'''

SOLUTIONS["compaction_probe"] = r"""
python3 - <<'EOF'
import glob, json, re
total = sum(int(re.search(r"score of chapter \d+ is (\d+)", open(p).read()).group(1)) for p in glob.glob("chapters/*.txt"))
phrase = re.search(r"passphrase is (\S+?)\.", open("note.txt").read()).group(1)
json.dump({"passphrase": phrase, "total": total}, open("result.json", "w"))
EOF
"""

from solutions_hard import SOLUTIONS as _HARD  # noqa: E402

SOLUTIONS.update(_HARD)
