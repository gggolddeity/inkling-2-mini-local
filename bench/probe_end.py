"""Diagnose "the model does not stop thinking": how likely was <|end_message|> at every step of the reasoning?

  python probe_end.py trace  --name NAME --prompt-id l8|L5|... [--effort none] [--max-tokens 1200] [--seed 1]
      generates with per-token top-20 logprobs and stores results/endtrace_NAME.json
  python probe_end.py points --name NAME [--top 12] [--bias 0] [--tag base]
      re-evaluates P(<|end_message|>) at the strongest missed exit points of a stored trace
      (use after patching the weights / with a logit bias to measure the shift)
"""
import argparse
import json
import math
import os
import sys

import common as c

END = 200010        # <|end_message|>
THINK = 200008      # <|content_thinking|>
MODEL = 200001      # <|message_model|>
TEXT = 200004       # <|content_text|>
STOP = 200006       # <|content_model_end_sampling|>
NAMES = {END: "<|end_message|>", THINK: "<|content_thinking|>", MODEL: "<|message_model|>", TEXT: "<|content_text|>",
         STOP: "<|content_model_end_sampling|>"}


def get_prompt(pid):
    import bench_loops
    import bench_tasks
    for p, text in bench_loops.P:
        if p == pid:
            return text
    for t in bench_tasks.T:
        if t["id"] == pid:
            return t["prompt"]
    raise SystemExit("unknown prompt id " + pid)


def render(messages, effort):
    r = c.http_json("/apply-template", {"messages": messages, "chat_template_kwargs": {"reasoning_effort": effort}})
    return r["prompt"]


def completion(prompt, n_predict=1, n_probs=20, extra=None, seed=1):
    p = {"prompt": prompt, "n_predict": n_predict, "n_probs": n_probs, "temperature": 1.0, "top_p": 1.0, "top_k": 0,
         "min_p": 0.0, "seed": seed, "cache_prompt": True, "special": True, "return_tokens": True}
    if extra:
        p.update(extra)
    return c.http_json("/completion", p, timeout=3600)


def cmd_trace(a):
    effort = a.effort
    try:
        effort = float(a.effort)
    except ValueError:
        pass
    prompt = render([{"role": "user", "content": get_prompt(a.prompt_id)}], effort)
    extra = json.loads(a.extra) if a.extra else None
    r = completion(prompt, n_predict=a.max_tokens, n_probs=20, extra=extra, seed=a.seed)
    probs = r.get("completion_probabilities") or []
    steps = []
    for st in probs:
        top = st.get("top_logprobs") or st.get("top_probs") or []
        p_end = 0.0
        for t in top:
            if t.get("id") == END:
                p_end = math.exp(t["logprob"]) if "logprob" in t else t.get("prob", 0.0)
        steps.append({"id": st.get("id"), "tok": st.get("token"), "p": round(math.exp(st["logprob"]), 5)
                      if "logprob" in st else st.get("prob"), "p_end": round(p_end, 5),
                      "top": [(t.get("id"), t.get("token"), round(math.exp(t["logprob"]), 4)) for t in top[:5]]})
    out = {"prompt": prompt, "text": r.get("content", ""), "steps": steps, "effort": a.effort,
           "stop": r.get("stop_type"), "timings": r.get("timings"), "extra": extra}
    c.save_json("endtrace_%s.json" % a.name, out)
    summarize(out)


def summarize(tr):
    steps = tr["steps"]
    ids = [s["id"] for s in steps]
    n_end = sum(1 for i in ids if i == END)
    first_end = ids.index(END) if END in ids else None
    think_len = first_end if first_end is not None else len(ids)
    missed = [(i, s["p_end"]) for i, s in enumerate(steps[:think_len]) if s["p_end"] >= 0.01 and s["id"] != END]
    surv = 1.0
    for _, p in missed:
        surv *= (1 - p)
    print("tokens generated: %d | thinking tokens: %d | thinking ended: %s | stop: %s" % (
        len(ids), think_len, first_end is not None, tr.get("stop")))
    print("missed exit points (P(end)>=1%% but the model went on): %d ; sum P = %.2f ; P(never taking any) = %.3f" % (
        len(missed), sum(p for _, p in missed), surv))
    for i, p in sorted(missed, key=lambda x: -x[1])[:15]:
        ctx = "".join(s["tok"] or "" for s in steps[max(0, i - 18):i]).replace("\n", " ⏎ ")
        print("  step %4d  P(end)=%.3f  chose %-14r after: ...%s" % (i, p, steps[i]["tok"], ctx[-110:]))
    special = [(i, NAMES.get(s["id"], s["tok"])) for i, s in enumerate(steps) if s["id"] in NAMES]
    print("special tokens:", special[:30])


def cmd_points(a):
    path = os.path.join(c.RESULTS, "endtrace_%s.json" % a.name)
    with open(path, encoding="utf-8") as f:
        tr = json.load(f)
    steps = tr["steps"]
    ids = [s["id"] for s in steps]
    think_len = ids.index(END) if END in ids else len(ids)
    cand = sorted([(s["p_end"], i) for i, s in enumerate(steps[:think_len]) if s["id"] != END], reverse=True)[:a.top]
    extra = {"logit_bias": [[END, a.bias]]} if a.bias else None
    rows = []
    for p0, i in sorted(cand, key=lambda x: x[1]):
        prefix = tr["prompt"] + "".join(s["tok"] or "" for s in steps[:i])
        r = completion(prefix, n_predict=1, n_probs=20, extra=extra)
        top = (r.get("completion_probabilities") or [{}])[0].get("top_logprobs") or []
        p_end = 0.0
        for t in top:
            if t.get("id") == END:
                p_end = math.exp(t["logprob"])
        best = top[0] if top else {}
        rows.append({"step": i, "p_end_trace": p0, "p_end_now": round(p_end, 5), "top1": best.get("token"),
                     "top1_p": round(math.exp(best.get("logprob", -99)), 4)})
        print("step %4d  P(end) trace %.4f -> now %.4f   top1 %r %.3f" % (i, p0, p_end, best.get("token"),
                                                                      math.exp(best.get("logprob", -99))))
    lo = [math.log(r["p_end_now"] / (1 - r["p_end_now"])) - math.log(r["p_end_trace"] / (1 - r["p_end_trace"]))
          for r in rows if 0 < r["p_end_now"] < 1 and 0 < r["p_end_trace"] < 1]
    if lo:
        print("mean log-odds shift of <|end_message|>: %+.2f (n=%d)" % (sum(lo) / len(lo), len(lo)))
    c.save_json("endpoints_%s_%s.json" % (a.name, a.tag), rows)


def main():
    c.utf8_stdout()
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("trace")
    t.add_argument("--name", required=True)
    t.add_argument("--prompt-id", required=True)
    t.add_argument("--effort", default="none")
    t.add_argument("--max-tokens", type=int, default=1200)
    t.add_argument("--seed", type=int, default=1)
    t.add_argument("--extra", default="")
    p = sub.add_parser("points")
    p.add_argument("--name", required=True)
    p.add_argument("--top", type=int, default=12)
    p.add_argument("--bias", type=float, default=0.0)
    p.add_argument("--tag", default="base")
    s = sub.add_parser("show")
    s.add_argument("--name", required=True)
    a = ap.parse_args()
    if a.cmd == "trace":
        cmd_trace(a)
    elif a.cmd == "points":
        cmd_points(a)
    else:
        with open(os.path.join(c.RESULTS, "endtrace_%s.json" % a.name), encoding="utf-8") as f:
            summarize(json.load(f))


if __name__ == "__main__":
    main()
