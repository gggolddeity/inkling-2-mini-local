#!/usr/bin/env python3
"""Start llama-server for Inkling 2 Mini with a layout that fits the local GPU.

  python serve.py                      chat:  16k context, f16 KV cache
  python serve.py --mode agent         agent: 64k context, 4-bit KV cache (agent harnesses need 7k for their prompt)
  python serve.py --mode long          long:  131k context, 8-bit KV cache
  python serve.py --lan                also listen on the LAN address and require the key from api_key.txt
  python serve.py --dry-run            only print the computed layout and the command

Why a script: Inkling 2 Mini is a looped MoE (24 layers, layers 6-17 run 3 times per token, 128 experts each).
The expert weights are ~16 GB, everything else is ~1.3 GB. On a small card the non-expert part and the KV cache
go to the GPU and as many expert layers as fit follow, looped layers first because they are used three times.
`--no-op-offload` is mandatory for partial layouts: without it llama.cpp copies the CPU-resident experts of the
looped layers into the GPU compute buffer (~6.7 GB) on every load.
"""
import argparse
import os
import secrets
import shutil
import socket
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))

# Memory model in MiB, measured with `llama-fit-params` on the NVFP4 GGUF (llama.cpp b12835).
BASE_MIB = 1264                  # embeddings, attention, norms, loop controllers
COMPUTE_MIB = 790                # compute buffer at -ub 512
EXPERT_NVFP4_MIB = 547           # experts of one layer, layers 0-19
EXPERT_Q8_MIB = 1040             # experts of one layer, layers 20-23 (stored as Q8_0)
KV_FIXED_MIB = {"f16": 243, "q8_0": 134, "q4_0": 74}             # sliding-window layers, independent of -c
KV_PER_TOKEN_MIB = {"f16": 0.03125, "q8_0": 0.0166, "q4_0": 0.0088}  # 8 global-attention layer passes
LOOPED = list(range(6, 18))
GPU_ORDER = LOOPED + [0, 1, 2, 3, 4, 5, 18, 19, 20, 21, 22, 23]   # which experts go to the GPU first

MODES = {
    "chat": {"ctx": 16384, "kv": "f16"},
    "agent": {"ctx": 65536, "kv": "q4_0"},
    "long": {"ctx": 131072, "kv": "q8_0"},
}


def gpu_free_mib():
    """(free, total) MiB of the first NVIDIA GPU, or (0, 0) when there is none."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return 0, 0
    try:
        out = subprocess.run([exe, "--query-gpu=memory.free,memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=20).stdout.strip().splitlines()[0]
        free, total = [int(x) for x in out.split(",")]
        return free, total
    except Exception:
        return 0, 0


def context_mib(ctx, kv):
    extra_compute = max(0, ctx - 100000) * 0.0068          # the compute buffer grows with very long contexts
    return KV_FIXED_MIB[kv] + ctx * KV_PER_TOKEN_MIB[kv] + extra_compute


def plan_layout(free_mib, ctx, kv, margin_mib, forced_layers=None):
    """Return (gpu_expert_layers, estimated_vram_mib). Empty list = all experts on the CPU; None = no GPU."""
    fixed = BASE_MIB + COMPUTE_MIB + context_mib(ctx, kv)
    if free_mib <= 0 or free_mib - margin_mib < fixed:
        return None, 0
    budget = free_mib - margin_mib - fixed
    chosen, used = [], 0
    for layer in GPU_ORDER:
        cost = EXPERT_Q8_MIB if layer >= 20 else EXPERT_NVFP4_MIB
        if forced_layers is not None and len(chosen) >= forced_layers:
            break
        if forced_layers is None and used + cost > budget:
            break
        chosen.append(layer)
        used += cost
    return chosen, int(fixed + used)


def port_busy(port, host="127.0.0.1"):
    """True if something already accepts connections on host:port (Windows lets two servers share a port)."""
    try:
        with socket.create_connection((host, port), timeout=1):
            return True
    except OSError:
        return False


def lan_address():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))          # no packet is sent; this only selects the outgoing interface
        return s.getsockname()[0]
    finally:
        s.close()


def find_llama_server(explicit):
    cands = [explicit] if explicit else []
    runtime = os.path.join(ROOT, "runtime")
    if os.path.isdir(runtime):
        for d in sorted(os.listdir(runtime), reverse=True):
            cands += [os.path.join(runtime, d, "llama-server.exe"), os.path.join(runtime, d, "llama-server")]
    cands.append(shutil.which("llama-server") or "")
    for c in cands:
        if c and os.path.isfile(c):
            return c
    sys.exit("llama-server not found: run install.py or pass --llama-server PATH")


def find_model(explicit, original):
    if explicit:
        return explicit
    names = ["Inkling-2-Mini-NVFP4.gguf"] if original else ["Inkling-2-Mini-NVFP4-endfix.gguf",
                                                             "Inkling-2-Mini-NVFP4.gguf"]
    for n in names:
        p = os.path.join(ROOT, "models", n)
        if os.path.isfile(p):
            return p
    sys.exit("model not found in models/: run install.py or pass --model PATH")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mode", choices=sorted(MODES), default="chat")
    ap.add_argument("--ctx", type=int, default=0, help="override the context size of the mode")
    ap.add_argument("--kv", choices=sorted(KV_PER_TOKEN_MIB), default="", help="override the KV cache type")
    ap.add_argument("--gpu-expert-layers", type=int, default=-1,
                    help="force the number of expert layers on the GPU (default: as many as fit)")
    ap.add_argument("--vram-margin", type=int, default=250, help="MiB of free VRAM to leave untouched")
    ap.add_argument("--cpu", action="store_true", help="do not use the GPU at all")
    ap.add_argument("--original", action="store_true", help="use the unpatched upstream weights")
    ap.add_argument("--model", default="")
    ap.add_argument("--llama-server", default="")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8090)  # 8080 is often taken (dev servers, Docker)
    ap.add_argument("--lan", action="store_true", help="also listen on the LAN address; requires an API key")
    ap.add_argument("--lan-ip", default="", help="LAN address to bind (default: auto-detect)")
    ap.add_argument("--api-key-file", default=os.path.join(ROOT, "api_key.txt"))
    ap.add_argument("--effort", default="low", help="default reasoning effort: none|minimal|low|medium|high")
    ap.add_argument("--reasoning-budget", type=int, default=1024,
                    help="hard cap on thinking tokens per answer; the main guard against reasoning loops")
    ap.add_argument("--min-p", type=float, default=0.05)
    ap.add_argument("--threads", type=int, default=0)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("extra", nargs="*", help="extra llama-server arguments (after --)")
    a = ap.parse_args()

    ctx = a.ctx or MODES[a.mode]["ctx"]
    kv = a.kv or MODES[a.mode]["kv"]
    cores = os.cpu_count() or 4
    t_gen = a.threads or max(1, cores // 2)       # physical cores for generation
    t_batch = cores                               # all logical cores for prompt processing

    cmd = [find_llama_server(a.llama_server), "-m", find_model(a.model, a.original), "--jinja", "-np", "1",
           "-c", str(ctx), "-ctk", kv, "-ctv", kv, "-t", str(t_gen), "-tb", str(t_batch),
           "--temp", "1.0", "--top-p", "1.0", "--top-k", "0", "--min-p", str(a.min_p),
           "--reasoning-effort", a.effort, "--reasoning-budget", str(a.reasoning_budget)]

    free, total = (0, 0) if a.cpu else gpu_free_mib()
    forced = a.gpu_expert_layers if a.gpu_expert_layers >= 0 else None
    layers, est = plan_layout(free, ctx, kv, a.vram_margin, forced)
    if layers is None:
        layout = "CPU only" + ("" if a.cpu else " (no NVIDIA GPU with enough free memory)")
        cmd += ["--device", "none"]
    elif len(layers) == 24:
        layout = "everything on the GPU"
        cmd += ["-ngl", "99"]
    else:
        cpu_layers = [str(i) for i in range(24) if i not in layers]
        layout = "attention + KV on GPU, experts of layers %s on GPU, the rest on CPU" % (sorted(layers) or "none")
        cmd += ["-ngl", "99", "--no-op-offload"]
        cmd += ["--cpu-moe"] if not layers else ["-ot", r"blk\.(%s)\.ffn_.*_exps.*=CPU" % "|".join(cpu_layers)]
    if ctx > 100000:
        cmd += ["--cache-ram", "0"]               # do not keep copies of huge prompts in system RAM

    host = a.host
    if a.lan:
        ip = a.lan_ip or lan_address()
        if not os.path.isfile(a.api_key_file):
            with open(a.api_key_file, "w", encoding="utf-8", newline="\n") as f:
                f.write("sk-inkling-" + secrets.token_hex(32) + "\n")
        host = "127.0.0.1,%s" % ip
        cmd += ["--api-key-file", a.api_key_file, "--cors-origins", "localhost"]
    cmd += ["--host", host, "--port", str(a.port)] + a.extra

    print("mode %s | context %d | KV %s | GPU free %d of %d MiB | estimated VRAM %s MiB" % (
        a.mode, ctx, kv, free, total, est or "-"))
    print("layout:", layout)
    print("listening on %s port %d%s" % (host, a.port, " (API key in %s)" % a.api_key_file if a.lan else ""))
    if a.dry_run:
        print(" ".join('"%s"' % c if (" " in c or "|" in c) else c for c in cmd))
        return
    if port_busy(a.port):
        sys.exit("port %d is already in use: a model server (or another program) is running there. "
                 "Stop it first - two servers on one port share the CPU, RAM and GPU and both crawl." % a.port)
    sys.stdout.flush()
    try:
        sys.exit(subprocess.call(cmd))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
