"""Speed / memory sweep over llama-server offload configurations.

Usage: python bench_speed.py [config ...]     (no args = all configs)
"""
import os
import sys

import common as c

# Experts of every layer except the listed ones stay on the CPU.
ALL = list(range(24))


def experts_cpu_except(gpu_layers):
    cpu = [str(i) for i in ALL if i not in gpu_layers]
    return ["-ngl", "99", "-ot", r"blk\.(%s)\.ffn_.*_exps.*=CPU" % "|".join(cpu)]


# NOTE: the GPU compute buffer of this architecture is ~13.3 MiB per token of -ub (6.8 GiB at the default
# -ub 512), so on a 6 GiB card -ub must be lowered or the driver silently spills into shared system memory.
ATTN = ["-ngl", "99", "--cpu-moe"]
NOPO = ["--no-op-offload"]
CONFIGS = {
    # name: (extra args, note)
    "auto": ([], "llama.cpp default (--fit on picks the offload itself)"),
    "cpu": (["-ngl", "0", "-ub", "128"], "CPU only, ub128"),
    "gpu_attn": (ATTN, "attention on GPU, experts on CPU, default ub512 (VRAM overflow!)"),
    "attn_ub256": (ATTN + ["-ub", "256"], "attention on GPU, experts on CPU, ub256"),
    "attn_ub128": (ATTN + ["-ub", "128"], "attention on GPU, experts on CPU, ub128"),
    "attn_ub64": (ATTN + ["-ub", "64"], "attention on GPU, experts on CPU, ub64"),
    "attn_ub128_t12": (ATTN + ["-ub", "128", "-t", "12"], "attn_ub128 with 12 threads"),
    "attn_ub128_t10": (ATTN + ["-ub", "128", "-t", "10", "-tb", "12"], "attn_ub128, 10 gen threads / 12 batch"),
    # --no-op-offload: without it llama.cpp runs the MoE of the 12 looped layers on the GPU even when their
    # expert weights live on the CPU and copies ~500 MiB per layer into the GPU compute buffer (6.7 GiB).
    "cpu_only": (["--device", "none"], "CPU only (GPU not used at all)"),
    "attn_nopo": (ATTN + NOPO, "attention on GPU, all experts on CPU, --no-op-offload"),
    "hyb2_nopo": (experts_cpu_except([6, 7]) + NOPO, "nopo + experts of looped layers 6-7 on GPU"),
    "hyb3_nopo": (experts_cpu_except([6, 7, 8]) + NOPO, "nopo + experts of looped layers 6-8 on GPU"),
    "hyb4_nopo": (experts_cpu_except([6, 7, 8, 9]) + NOPO, "nopo + experts of looped layers 6-9 on GPU"),
    "hyb4_tb12": (experts_cpu_except([6, 7, 8, 9]) + NOPO + ["-t", "6", "-tb", "12"], "hyb4_nopo, 6 gen / 12 batch threads"),
    "hyb5_tb12": (experts_cpu_except([6, 7, 8, 9, 10]) + NOPO + ["-t", "6", "-tb", "12"], "nopo + experts of layers 6-10 on GPU, 6/12 threads"),
    "hyb3_nopo_t12": (experts_cpu_except([6, 7, 8]) + NOPO + ["-t", "12"], "hyb3_nopo with 12 threads"),
    "hyb3_nopo_t8": (experts_cpu_except([6, 7, 8]) + NOPO + ["-t", "8"], "hyb3_nopo with 8 threads"),
    "hyb3_nopo_ub1024": (experts_cpu_except([6, 7, 8]) + NOPO + ["-ub", "1024", "-b", "1024"], "hyb3_nopo, ub1024"),
    "hyb3_nopo_nommap": (experts_cpu_except([6, 7, 8]) + NOPO + ["--load-mode", "none"], "hyb3_nopo, no mmap"),
    "hyb1_ub128": (experts_cpu_except([6]) + ["-ub", "128"], "ub128 + experts of looped layer 6 on GPU"),
    "hyb2_ub128": (experts_cpu_except([6, 7]) + ["-ub", "128"], "ub128 + experts of looped layers 6-7 on GPU"),
    "hyb2_ub64": (experts_cpu_except([6, 7]) + ["-ub", "64"], "ub64 + experts of looped layers 6-7 on GPU"),
    "hyb3_ub64": (experts_cpu_except([6, 7, 8]) + ["-ub", "64"], "ub64 + experts of looped layers 6-8 on GPU"),
    "hyb4_ub64": (experts_cpu_except([6, 7, 8, 9]) + ["-ub", "64"], "ub64 + experts of looped layers 6-9 on GPU"),
    "hyb4_ub32": (experts_cpu_except([6, 7, 8, 9]) + ["-ub", "32"], "ub32 + experts of looped layers 6-9 on GPU"),
    "hyb5_ub32": (experts_cpu_except([6, 7, 8, 9, 10]) + ["-ub", "32"], "ub32 + experts of looped layers 6-10 on GPU"),
}


def long_prompt(n_words=1100):
    path = os.path.join(c.ROOT, "data", "wikitext", "wikitext-2-raw", "wiki.test.raw")
    with open(path, "r", encoding="utf-8") as f:
        text = f.read()
    ws = text.split()
    return " ".join(ws[200:200 + n_words])


def run_config(name):
    args, note = CONFIGS[name]
    c.log("=== %s: %s" % (name, note))
    gpu0, _ = c.gpu_mem_mb()
    proc = c.start_server(args, ctx=8192, log_name="server_speed_%s.log" % name)
    if proc is None:
        c.log("FAILED to start; log tail:\n" + c.tail(os.path.join(c.RESULTS, "server_speed_%s.log" % name), 25))
        return {"config": name, "note": note, "ok": False}
    res = {"config": name, "note": note, "ok": True, "load_s": round(proc._load_s, 1)}
    try:
        # warm-up (touches the mmapped weights)
        c.chat([{"role": "user", "content": "Say hi."}], max_tokens=16, effort="none")
        # prompt processing: ~1.5k tokens in, short answer out
        doc = long_prompt()
        r1 = c.chat([{"role": "user", "content": doc + "\n\nSummarize the text above in two sentences."}],
                    max_tokens=96, effort="none", extra={"cache_prompt": False})
        # generation: short prompt, long answer
        r2 = c.chat([{"role": "user", "content": "Write a detailed 300-word explanation of how a refrigerator works."}],
                    max_tokens=256, effort="none", extra={"cache_prompt": False})
        gpu1, gtot = c.gpu_mem_mb()
        ws, pm = c.proc_mem_mb(proc.pid)
        res.update({
            "pp_tokens": r1["timings"].get("prompt_n"),
            "pp_tps": round(r1["timings"].get("prompt_per_second", 0), 1),
            "tg_tps_after_long": round(r1["timings"].get("predicted_per_second", 0), 2),
            "tg_tokens": r2["timings"].get("predicted_n"),
            "tg_tps": round(r2["timings"].get("predicted_per_second", 0), 2),
            "vram_used_mb": gpu1, "vram_before_mb": gpu0, "vram_total_mb": gtot,
            "ram_workingset_mb": ws, "ram_private_mb": pm, "free_ram_mb": c.free_ram_mb(),
            "sample": r2["content"][:200],
        })
        c.log("pp %.1f t/s (%s tok) | tg %.2f t/s | VRAM %s/%s MiB | RSS %s MiB" % (
            res["pp_tps"], res["pp_tokens"], res["tg_tps"], gpu1, gtot, ws))
    except Exception as e:
        res.update({"ok": False, "error": repr(e)})
        c.log("ERROR", repr(e), "\n" + c.tail(proc._logpath, 15))
    finally:
        c.stop_server(proc)
    return res


def main():
    c.utf8_stdout()
    names = sys.argv[1:] or list(CONFIGS)
    out_path = os.path.join(c.RESULTS, "speed.json")
    results = []
    if os.path.exists(out_path):
        import json
        with open(out_path, encoding="utf-8") as f:
            results = [r for r in json.load(f) if r["config"] not in names]
    for n in names:
        results.append(run_config(n))
        c.save_json("speed.json", results)
    print("\n%-14s %8s %8s %9s %9s  %s" % ("config", "pp t/s", "tg t/s", "VRAM MiB", "RSS MiB", "note"))
    for r in results:
        if r.get("ok"):
            print("%-14s %8.1f %8.2f %9s %9s  %s" % (r["config"], r["pp_tps"], r["tg_tps"], r["vram_used_mb"],
                                                   r["ram_workingset_mb"], r["note"]))
        else:
            print("%-14s FAILED  %s" % (r["config"], r.get("error", "")))


if __name__ == "__main__":
    main()
