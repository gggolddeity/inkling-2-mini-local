"""Final hidden states for stored generation traces + a targeted rank-1 edit of the <|end_message|> output row.

  python hidden_states.py extract            (server must run with --embeddings --pooling none)
  python hidden_states.py verify             check that logit = softcap(h . W_row) reproduces the logged probabilities
  python hidden_states.py fit --boost 2.5    ridge-fit a direction d: h.d ~ +boost at missed thinking exits, ~0 elsewhere
"""
import argparse
import glob
import json
import math
import os
import sys

import numpy as np

import common as c
import gguf_patch

END, THINK, MODEL, TEXT, STOP = 200010, 200008, 200001, 200004, 200006
HS_DIR = os.path.join(c.RESULTS, "hidden")
SOFTCAP = 30.0


def phases(ids):
    """Label every generated step: 'think', 'answer' or 'struct' (headers / end markers themselves count by context)."""
    ph, cur = [], "struct"
    for t in ids:
        if t == THINK:
            ph.append("struct"); cur = "think"
        elif t == TEXT:
            ph.append("struct"); cur = "answer"
        elif t in (MODEL, STOP):
            ph.append("struct"); cur = "struct"
        else:
            ph.append(cur)          # END is predicted from inside the current phase
            if t == END:
                cur = "struct"
    return ph


def cmd_extract(a):
    os.makedirs(HS_DIR, exist_ok=True)
    for path in sorted(glob.glob(os.path.join(c.RESULTS, "endtrace_%s.json" % a.pattern))):
        name = os.path.basename(path)[len("endtrace_"):-5]
        out = os.path.join(HS_DIR, name + ".npz")
        if os.path.exists(out) and not a.force:
            continue
        with open(path, encoding="utf-8") as f:
            tr = json.load(f)
        steps = tr["steps"]
        if not steps:
            continue
        pids = c.http_json("/tokenize", {"content": tr["prompt"], "parse_special": True})["tokens"]
        sids = [s["id"] for s in steps]
        seq = pids + sids[:-1]
        r = c.http_json("/embeddings", {"content": seq, "embd_normalize": -1}, timeout=3600)
        item = r[0] if isinstance(r, list) else r
        emb = np.asarray(item["embedding"], dtype=np.float32)
        if emb.ndim != 2 or emb.shape[0] != len(seq):
            c.log("SKIP %s: embedding shape %s vs %d tokens" % (name, emb.shape, len(seq)))
            continue
        H = emb[len(pids) - 1:]                       # H[i] predicts generated step i
        np.savez_compressed(out, H=H, ids=np.asarray(sids), p_end=np.asarray([s["p_end"] for s in steps], np.float32),
                            p=np.asarray([s["p"] for s in steps], np.float32))
        c.log("%s: %d steps, |h| mean %.2f" % (name, len(sids), float(np.linalg.norm(H, axis=1).mean())))


def load_all(pattern="*"):
    data = []
    for path in sorted(glob.glob(os.path.join(HS_DIR, pattern + ".npz"))):
        z = np.load(path)
        ids = z["ids"].tolist()
        data.append({"name": os.path.basename(path)[:-4], "H": z["H"], "ids": ids, "p_end": z["p_end"], "p": z["p"],
                     "phase": phases(ids)})
    return data


def rows(token_ids):
    base, n_cols, _ = gguf_patch.locate(c.MODEL, "output.weight")
    W = {}
    with open(c.MODEL, "rb") as f:
        for t in token_ids:
            off, nb = gguf_patch.row_span(base, n_cols, t)
            f.seek(off)
            W[t] = np.asarray(gguf_patch.decode_row(f.read(nb)), dtype=np.float32)
    return W


def softcap(z):
    return SOFTCAP * np.tanh(z / SOFTCAP)


def cmd_verify(a):
    data = load_all(a.pattern)
    with open(os.path.join(c.RESULTS, "endtrace_%s.json" % data[0]["name"]), encoding="utf-8") as f:
        tr = json.load(f)
    d = data[0]
    need = set()
    for s in tr["steps"]:
        for t in s["top"][:3]:
            need.add(t[0])
    W = rows(sorted(need))
    errs, scales = [], []
    for i, s in enumerate(tr["steps"]):
        top = [t for t in s["top"][:3] if t[2] > 1e-3]
        if len(top) < 2:
            continue
        h = d["H"][i]
        za, zb = float(h @ W[top[0][0]]), float(h @ W[top[1][0]])
        want = math.log(top[0][2]) - math.log(top[1][2])
        errs.append((softcap(za) - softcap(zb)) - want)
        if abs(za - zb) > 0.5:
            scales.append(want / (za - zb))
    errs = np.asarray(errs)
    print("pairs: %d | log-odds error with scale 1: mean %.3f, mean|err| %.3f, max|err| %.3f" % (
        len(errs), errs.mean(), np.abs(errs).mean(), np.abs(errs).max()))
    if scales:
        print("implied logit scale (want / raw diff): median %.3f" % float(np.median(scales)))
    zs = [float(d["H"][i] @ W[s["top"][0][0]]) for i, s in enumerate(tr["steps"][:200])]
    print("raw top-1 logit h.w: mean %.2f, min %.2f, max %.2f" % (np.mean(zs), np.min(zs), np.max(zs)))


def annotate(data):
    """Add z_end (raw logit of <|end_message|>), z_cho (raw logit of the sampled token) and an estimate of
    P(end) for every step (the trace only has it when END was in the top-20)."""
    need = {END}
    for d in data:
        need.update(d["ids"])
    W = rows(sorted(need))
    for d in data:
        H = d["H"].astype(np.float64)
        d["z_end"] = H @ W[END].astype(np.float64)
        d["z_cho"] = np.asarray([float(H[i] @ W[t]) for i, t in enumerate(d["ids"])])
        est = d["p"] * np.exp(softcap(d["z_end"]) - softcap(d["z_cho"]))
        d["pe"] = np.where(d["p_end"] > 0, d["p_end"], np.minimum(est, 0.02))
    return W[END].astype(np.float64)


def new_pe(pe, z, dz):
    """P(end) after the raw logit moves by dz (odds multiply by exp of the soft-capped change)."""
    dl = softcap(z + dz) - softcap(z)
    odds = pe / np.maximum(1e-12, 1 - pe) * np.exp(dl)
    return odds / (1 + odds), dl


def collect(data, thr):
    S = {"pos": [], "ans": [], "think": []}
    for d in data:
        for i, ph in enumerate(d["phase"]):
            pe, tid = float(d["p_end"][i]), d["ids"][i]
            if ph == "think":
                S["pos" if thr <= pe <= 0.97 else "think"].append((d["name"], i))
            elif ph == "answer" and tid != END:
                S["ans"].append((d["name"], i))
    return S


def cmd_fit(a):
    data = load_all(a.pattern)
    w_end = annotate(data)
    by = {d["name"]: d for d in data}
    S = collect(data, a.thr)
    print("samples: thinking exits=%d  answer steps=%d  other thinking steps=%d  traces=%d" % (
        len(S["pos"]), len(S["ans"]), len(S["think"]), len(data)))

    def arr(lst, key):
        return np.asarray([by[n][key][i] for n, i in lst], dtype=np.float64)

    def mat(lst):
        return np.stack([by[n]["H"][i] for n, i in lst]).astype(np.float64) if lst else np.zeros((0, 2304))

    zp = arr(S["pos"], "z_end")
    print("raw END logit at exits: mean %.1f (p10 %.1f, p90 %.1f) | at answer steps: mean %.1f | other thinking: mean %.1f"
          % (zp.mean(), np.percentile(zp, 10), np.percentile(zp, 90), arr(S["ans"], "z_end").mean(),
             arr(S["think"], "z_end").mean()))

    def target(z):
        # raw-logit change that lifts the soft-capped logit by `boost` (clipped below the cap)
        want = np.minimum(softcap(z) + a.boost, SOFTCAP - 0.25)
        return SOFTCAP * np.arctanh(want / SOFTCAP) - z

    def fit(sets):
        X = np.vstack([mat(sets["pos"]), mat(sets["ans"]), mat(sets["think"])])
        y = np.concatenate([target(arr(sets["pos"], "z_end")), np.zeros(len(sets["ans"])), np.zeros(len(sets["think"]))])
        w = np.concatenate([np.full(len(sets["pos"]), a.w_pos), np.full(len(sets["ans"]), a.w_ans),
                            np.ones(len(sets["think"]))])
        Xw = X * w[:, None]
        return np.linalg.solve(X.T @ Xw + a.ridge * np.eye(X.shape[1]), Xw.T @ y)

    def report(title, sets, dz_of):
        print(title)
        for k in ("pos", "ans", "think"):
            if not sets[k]:
                continue
            pe, z = arr(sets[k], "pe"), arr(sets[k], "z_end")
            pn, dl = new_pe(pe, z, dz_of(sets[k]))
            if k == "pos":
                print("   exits:   logit shift mean %+.2f (p10 %+.2f, p90 %+.2f) | mean P(end) %.3f -> %.3f | n=%d" % (
                    dl.mean(), np.percentile(dl, 10), np.percentile(dl, 90), pe.mean(), pn.mean(), len(pe)))
            else:
                print("   %-7s steps with P(end)>=5%%: %d -> %d ; >=20%%: %d -> %d ; expected early ends per 1000 "
                      "steps %.2f -> %.2f | n=%d" % (k + ":", (pe >= .05).sum(), (pn >= .05).sum(), (pe >= .2).sum(),
                                                    (pn >= .2).sum(), 1000 * pe.mean(), 1000 * pn.mean(), len(pe)))

    names = sorted(by)
    folds = [names[k::5] for k in range(5)]
    ho = {"pos": [], "ans": [], "think": []}
    dz_ho = {}
    for fold in folds:
        tr = {k: [x for x in v if x[0] not in fold] for k, v in S.items()}
        te = {k: [x for x in v if x[0] in fold] for k, v in S.items()}
        dd = fit(tr)
        for k in te:
            for x, v in zip(te[k], (mat(te[k]) @ dd).tolist() if te[k] else []):
                dz_ho[x] = v
            ho[k].extend(te[k])
    report("HELD-OUT traces, direction fit (5-fold):", ho, lambda lst: np.asarray([dz_ho[x] for x in lst]))
    for f in (1.15, 1.3, 1.5):
        report("naive whole-row scale x%.2f:" % f, S, lambda lst, f=f: (f - 1) * arr(lst, "z_end"))
    d = fit(S)
    report("IN-SAMPLE, final direction:", S, lambda lst: mat(lst) @ d)
    print("direction |d| = %.4f (row |w| = %.4f), cos(d, w_end) = %.3f" % (
        np.linalg.norm(d), np.linalg.norm(w_end), float(d @ w_end / (np.linalg.norm(d) * np.linalg.norm(w_end)))))
    out = os.path.join(c.RESULTS, a.out)
    with open(out, "w", encoding="utf-8") as f:
        json.dump([float(x) for x in d], f)
    print("direction ->", out)


def main():
    c.utf8_stdout()
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("extract"); e.add_argument("--pattern", default="*"); e.add_argument("--force", action="store_true")
    v = sub.add_parser("verify"); v.add_argument("--pattern", default="*")
    f = sub.add_parser("fit")
    f.add_argument("--pattern", default="*"); f.add_argument("--boost", type=float, default=2.5)
    f.add_argument("--thr", type=float, default=0.02); f.add_argument("--ridge", type=float, default=2e5)
    f.add_argument("--w-pos", type=float, default=20.0); f.add_argument("--w-ans", type=float, default=3.0)
    f.add_argument("--max-neg", type=int, default=6000); f.add_argument("--out", default="end_dir.json")
    a = ap.parse_args()
    {"extract": cmd_extract, "verify": cmd_verify, "fit": cmd_fit}[a.cmd](a)


if __name__ == "__main__":
    main()
