"""Context-length benchmark: key/value retrieval from a synthetic registry of growing size.

For every target size N the prompt holds ~N tokens of unique records; the model must return the codes of
5 records located at 5/25/50/75/95 % depth. Measures recall, prompt-processing speed and memory.

Usage: python bench_context.py --tag NAME --sizes 4000,16000,32000 [--effort none]
The server must already be running with a large enough -c.
"""
import argparse
import json
import random
import re
import sys
import time

import common as c

FIRST = ["Anna", "Boris", "Clara", "Dmitri", "Elena", "Farid", "Greta", "Hugo", "Irina", "Jonas", "Karim", "Lena",
         "Marat", "Nina", "Oleg", "Petra", "Quentin", "Rosa", "Sergei", "Tanya", "Ulrich", "Vera", "Wim", "Yana"]
LAST = ["Abramov", "Becker", "Costa", "Dvorak", "Eriksen", "Fomin", "Garcia", "Haas", "Ivanov", "Jensen", "Kozlov",
        "Lindqvist", "Morozov", "Novak", "Orlov", "Petrov", "Quint", "Rossi", "Sokolov", "Tamm", "Usov", "Volkov"]
DEPT = ["logistics", "finance", "research", "support", "security", "design", "legal", "sales", "quality", "energy"]
CITY = ["Kazan", "Porto", "Tartu", "Lyon", "Graz", "Omsk", "Turin", "Gdansk", "Bergen", "Split", "Perm", "Utrecht"]


def make_records(n, seed=7):
    rnd = random.Random(seed)
    ids = rnd.sample(range(100000, 999999), n)
    recs = []
    for i in ids:
        code = "%s-%04d" % ("".join(rnd.choice("ABCDEFGHJKLMNPQRSTUVWXYZ") for _ in range(3)), rnd.randrange(10000))
        recs.append((i, code, "Record %d: %s %s, %s department, office in %s, badge code %s." % (
            i, rnd.choice(FIRST), rnd.choice(LAST), rnd.choice(DEPT), rnd.choice(CITY), code)))
    return recs


def main():
    c.utf8_stdout()
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", required=True)
    ap.add_argument("--sizes", default="4000,16000,32000")
    ap.add_argument("--effort", default="none")
    ap.add_argument("--max-tokens", type=int, default=400)
    a = ap.parse_args()
    if not c.server_alive():
        sys.exit("server is not running")
    sizes = [int(x) for x in a.sizes.split(",")]
    recs = make_records(60000)
    sample = "\n".join(r[2] for r in recs[:400])
    tpl = len(c.tokenize(sample)) / 400.0
    c.log("tokens per record: %.2f" % tpl)
    rows = []
    for n in sizes:
        k = max(10, int((n - 250) / tpl))
        part = recs[:k]
        depths = [0.05, 0.25, 0.50, 0.75, 0.95]
        picks = [part[min(k - 1, int(d * k))] for d in depths]
        q = ("Below is an employee registry.\n\n" + "\n".join(r[2] for r in part) +
             "\n\nUsing only the registry above, give the badge codes of these records: " +
             ", ".join(str(p[0]) for p in picks) +
             ". Reply with a JSON object mapping each record number to its badge code and nothing else.")
        gpu0, _ = c.gpu_mem_mb()
        t0 = time.time()
        try:
            r = c.chat([{"role": "user", "content": q}], max_tokens=a.max_tokens, effort=a.effort,
                       extra={"cache_prompt": True, "reasoning_budget_tokens": 400}, timeout=6 * 3600)
        except Exception as e:
            c.log("size %d FAILED: %r" % (n, e))
            rows.append({"target": n, "ok": False, "error": repr(e)})
            c.save_json("context_%s.json" % a.tag, rows)
            break
        tm = r["timings"]
        text = r["content"]
        hit = [p[1] in text for p in picks]
        gpu1, _ = c.gpu_mem_mb()
        row = {
            "target": n, "prompt_tokens": r["usage"].get("prompt_tokens") or tm.get("prompt_n"),
            "processed_tokens": tm.get("prompt_n"), "cached_tokens": tm.get("cache_n"),
            "pp_tps": round(tm.get("prompt_per_second", 0), 1), "pp_seconds": round(tm.get("prompt_ms", 0) / 1000, 1),
            "tg_tps": round(tm.get("predicted_per_second", 0), 2), "recall": "%d/5" % sum(hit), "hits": hit,
            "depths": depths, "vram_mb": gpu1, "free_ram_mb": c.free_ram_mb(), "wall_s": round(time.time() - t0, 1),
            "finish": r["finish"], "answer": text[:400], "reasoning_chars": len(r["reasoning"]), "ok": True,
        }
        rows.append(row)
        c.log("ctx %7s tok | recall %s | pp %7.1f t/s (%6.1fs, %s new) | tg %5.2f t/s | VRAM %s | freeRAM %s" % (
            row["prompt_tokens"], row["recall"], row["pp_tps"], row["pp_seconds"], row["processed_tokens"],
            row["tg_tps"], gpu1, row["free_ram_mb"]))
        c.save_json("context_%s.json" % a.tag, rows)
    print(json.dumps([{k: v for k, v in r.items() if k not in ("answer", "hits", "depths")} for r in rows], indent=1))


if __name__ == "__main__":
    main()
