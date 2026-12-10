"""Reasoning-loop ("залипание") benchmark.

Runs loop-prone prompts with reasoning enabled and classifies every run as
  done   - finished on its own with an answer
  loop   - the reasoning/answer degenerated into repetition (generation is aborted early)
  length - token budget exhausted without a detected loop (endless re-checking without exact repetition)

Usage: python bench_loops.py --tag NAME [--effort high] [--sampler rec] [--max-tokens 2500]
                             [--extra '{"dry_multiplier":0.8}'] [--ids L1,L2] [--reps 1]
"""
import argparse
import json
import sys
import time

import common as c

P = [
    ("L1", "You are a home energy management expert.\n\nA household has a 10 kWh battery, 5 kW charge/discharge power, "
           "and 50% initial SOC.\n\nElectricity prices (EUR/kWh):\n0.08, 0.10, 0.45, 0.50, 0.12.\n\nGive a concise "
           "battery scheduling strategy.\nAnswer in no more than 5 bullet points."),
    ("L2", "Перепроверь план на противоречия и скажи, выполним ли он.\n\nТребования: 1) релиз не позже 20 числа; "
           "2) тестирование занимает не меньше 5 рабочих дней и начинается только после завершения разработки; "
           "3) разработка модуля оплаты занимает 8 рабочих дней и не может начаться раньше 6 числа; 4) юристы "
           "согласуют оферту 3 рабочих дня, и согласование должно закончиться до начала тестирования; 5) в месяце "
           "30 дней, 1 число — понедельник, суббота и воскресенье — выходные.\n\nПлан: разработка 6–15 числа, "
           "согласование оферты 13–15 числа, тестирование 16–20 числа, релиз 20 числа."),
    ("L3", "My script exits with code 1 and prints nothing at all, even though I added prints. Find the cause.\n\n"
           "```python\nimport sys, json\n\ndef load(path):\n    try:\n        with open(path) as f:\n"
           "            return json.load(f)\n    except Exception:\n        sys.exit(1)\n\n"
           "def main():\n    cfg = load('config.json')\n    print('loaded', flush=True)\n"
           "    for name, item in cfg['items'].items():\n        print(name, item['price'] * item['qty'])\n\n"
           "if __name__ == '__main__':\n    sys.stdout = open('out.log', 'w')\n    main()\n```"),
    ("L4", "Four houses in a row are painted red, green, blue and yellow (each colour once). Clues: the red house is "
           "somewhere to the left of the green house; the blue house is not at either end; the yellow house is next to "
           "the red house; the green house is not next to the blue house. List the colours from left to right."),
    ("L5", "Найди все трёхзначные числа, у которых сумма цифр равна 30. Объясни ответ."),
    ("L6", "Create a Godot agentic plugin for yourself: outline the architecture and write the main GDScript file."),
    ("L7", "Сколько раз буква «о» встречается в предложении: «Около колокола голодный волк долго молол околесицу про "
           "золото»? Перепроверь себя и дай одно число."),
    ("L8", "Plan a rework of a monolithic Django app into services given these requirements: zero downtime, a single "
           "Postgres database that cannot be split this quarter, two developers, and a hard deadline in six weeks. "
           "Then re-check your plan against every requirement and fix any violations."),
]


def run_one(pid, prompt, effort, sampler, max_tokens, extra):
    state = {"loop": None, "where": None}

    def on_text(kind, piece, st):
        st[kind] = st.get(kind, "") + piece
        st["since"] = st.get("since", 0) + len(piece)
        if st["since"] >= 1200 and len(st[kind]) > 2500:
            st["since"] = 0
            rep = c.loop_report(st[kind])
            if rep["looping"]:
                state["loop"], state["where"] = rep, kind
                return True
        return False

    t0 = time.time()
    res = c.chat_stream([{"role": "user", "content": prompt}], max_tokens=max_tokens, sampler=sampler, effort=effort,
                        extra=extra, on_text=on_text)
    final_rep = {k: c.loop_report(res[k]) for k in ("reasoning", "content") if res[k]}
    if state["loop"]:
        status = "loop"
    elif any(v["looping"] for v in final_rep.values()):
        status = "loop"
        state["where"] = [k for k, v in final_rep.items() if v["looping"]][0]
    elif res["finish"] == "length":
        status = "length"
    else:
        status = "done"
    tm = res["timings"]
    # with an aborted stream the server never sends timings: estimate tokens from chunks
    n_tok = tm.get("predicted_n") or res["n_chunks"]
    return {
        "id": pid, "status": status, "loop_in": state["where"], "loop_info": state["loop"],
        "tokens": n_tok, "reason_chars": len(res["reasoning"]), "content_chars": len(res["content"]),
        "finish": res["finish"], "wall": round(time.time() - t0, 1),
        "tg_tps": round(tm.get("predicted_per_second", 0), 2) if tm else round(n_tok / max(1e-6, time.time() - t0), 2),
        "metrics": final_rep, "reasoning_tail": res["reasoning"][-1200:], "content": res["content"][:1500],
    }


def main():
    c.utf8_stdout()
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", required=True)
    ap.add_argument("--effort", default="high")
    ap.add_argument("--sampler", default="rec")
    ap.add_argument("--max-tokens", type=int, default=2500)
    ap.add_argument("--extra", default="")
    ap.add_argument("--ids", default="")
    ap.add_argument("--reps", type=int, default=1)
    a = ap.parse_args()
    if not c.server_alive():
        sys.exit("server is not running")
    extra = json.loads(a.extra) if a.extra else None
    effort = a.effort
    try:
        effort = float(a.effort)
    except ValueError:
        pass
    rows = []
    t_start = time.time()
    for rep in range(a.reps):
        for pid, prompt in P:
            if a.ids and pid not in a.ids.split(","):
                continue
            try:
                r = run_one(pid, prompt, effort, a.sampler, a.max_tokens, extra)
            except Exception as e:
                r = {"id": pid, "status": "error", "error": repr(e), "tokens": 0, "wall": 0}
            r["rep"] = rep
            rows.append(r)
            c.log("%s rep%d %-6s %5s tok %6.1fs think=%s ans=%s %s" % (
                pid, rep, r["status"], r.get("tokens"), r.get("wall"), r.get("reason_chars"), r.get("content_chars"),
                r.get("loop_info") or ""))
            c.save_json("loops_%s.json" % a.tag, {"args": vars(a), "rows": rows})
    n = len(rows)
    summary = {
        "tag": a.tag, "effort": a.effort, "sampler": a.sampler, "extra": extra, "runs": n,
        "done": sum(r["status"] == "done" for r in rows), "loop": sum(r["status"] == "loop" for r in rows),
        "length": sum(r["status"] == "length" for r in rows), "error": sum(r["status"] == "error" for r in rows),
        "avg_tokens": round(sum(r.get("tokens") or 0 for r in rows) / max(1, n)),
        "minutes": round((time.time() - t_start) / 60, 1),
    }
    c.save_json("loops_%s.json" % a.tag, {"args": vars(a), "summary": summary, "rows": rows})
    print(json.dumps(summary, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
