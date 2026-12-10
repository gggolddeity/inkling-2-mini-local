"""Shared helpers for the Inkling-2-Mini local benchmarks (stdlib only)."""
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LLAMA_DIR = os.path.join(ROOT, "runtime", "llama-b12835")
MODEL = os.path.join(ROOT, "models", "Inkling-2-Mini-NVFP4.gguf")
RESULTS = os.path.join(ROOT, "results")
HOST = "127.0.0.1"
PORT = 8091
BASE = "http://%s:%d" % (HOST, PORT)

# Sampler presets. "rec" is what Thinking Machines / Unsloth recommend.
SAMPLERS = {
    "rec": {"temperature": 1.0, "top_p": 1.0, "top_k": 0, "min_p": 0.0},
    "minp": {"temperature": 1.0, "top_p": 1.0, "top_k": 0, "min_p": 0.1},
    "t06": {"temperature": 0.6, "top_p": 1.0, "top_k": 0, "min_p": 0.0},
    "greedy": {"temperature": 0.0, "top_p": 1.0, "top_k": 0, "min_p": 0.0},
    "server": {},   # no per-request overrides: whatever the server was started with
}

_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never proxy localhost


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def utf8_stdout():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


# ----------------------------------------------------------------- server

def http_json(path, payload=None, timeout=600, base=BASE):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(base + path, data=data, headers={"Content-Type": "application/json"})
    with _opener.open(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def server_alive():
    try:
        return http_json("/health", timeout=3).get("status") == "ok"
    except Exception:
        return False


def start_server(extra_args, ctx=8192, log_name="server.log", model=None, wait=900, port=PORT):
    """Start llama-server and wait until the model is loaded. Returns Popen or None on failure."""
    os.makedirs(RESULTS, exist_ok=True)
    log_path = os.path.join(RESULTS, log_name)
    args = [
        os.path.join(LLAMA_DIR, "llama-server.exe"),
        "-m", model or MODEL,
        "--host", HOST, "--port", str(port),
        "--jinja", "-c", str(ctx), "-np", "1",
        "--temp", "1.0", "--top-p", "1.0", "--top-k", "0", "--min-p", "0.0",
    ] + list(extra_args)
    lf = open(log_path, "w", encoding="utf-8", errors="replace")
    lf.write("CMD: " + " ".join(args) + "\n")
    lf.flush()
    proc = subprocess.Popen(args, stdout=lf, stderr=subprocess.STDOUT, cwd=LLAMA_DIR,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    proc._logfile = lf
    proc._logpath = log_path
    t0 = time.time()
    base = "http://%s:%d" % (HOST, port)
    while time.time() - t0 < wait:
        if proc.poll() is not None:
            lf.close()
            return None
        try:
            if http_json("/health", timeout=3, base=base).get("status") == "ok":
                proc._load_s = time.time() - t0
                return proc
        except Exception:
            pass
        time.sleep(1.0)
    stop_server(proc)
    return None


def stop_server(proc):
    if proc is None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=30)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    try:
        proc._logfile.close()
    except Exception:
        pass
    time.sleep(2.0)


def tail(path, n=40):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return "".join(f.readlines()[-n:])
    except Exception as e:
        return "<%s>" % e


def gpu_mem_mb():
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=20).stdout.strip().splitlines()[0]
        used, total = [int(x) for x in out.split(",")]
        return used, total
    except Exception:
        return None, None


def proc_mem_mb(pid):
    """(working set, private commit) in MiB for a pid, via PowerShell."""
    try:
        cmd = "$p=Get-Process -Id %d; '{0},{1}' -f $p.WorkingSet64,$p.PrivateMemorySize64" % pid
        out = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True,
                             timeout=30).stdout.strip()
        ws, pm = [int(x) for x in out.split(",")]
        return ws // 2**20, pm // 2**20
    except Exception:
        return None, None


def free_ram_mb():
    try:
        cmd = "(Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory"
        out = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True,
                             timeout=30).stdout.strip()
        return int(out) // 1024
    except Exception:
        return None


# ------------------------------------------------------------------- chat

def _payload(messages, max_tokens, sampler, effort, extra):
    p = {"messages": messages, "max_tokens": max_tokens, "cache_prompt": True}
    p.update(SAMPLERS[sampler] if isinstance(sampler, str) else sampler)
    if effort is not None and effort != "server":
        p["chat_template_kwargs"] = {"reasoning_effort": effort}
    if extra:
        p.update(extra)
    return p


def chat(messages, max_tokens=512, sampler="rec", effort="none", extra=None, timeout=3600):
    """Non-streaming chat. Returns dict(content, reasoning, tool_calls, finish, timings, wall)."""
    t0 = time.time()
    r = http_json("/v1/chat/completions", _payload(messages, max_tokens, sampler, effort, extra), timeout=timeout)
    ch = r["choices"][0]
    msg = ch.get("message", {})
    return {
        "content": msg.get("content") or "",
        "reasoning": msg.get("reasoning_content") or "",
        "tool_calls": msg.get("tool_calls") or [],
        "finish": ch.get("finish_reason"),
        "timings": r.get("timings", {}),
        "usage": r.get("usage", {}),
        "wall": time.time() - t0,
    }


def chat_stream(messages, max_tokens=512, sampler="rec", effort="none", extra=None, on_text=None, timeout=3600):
    """Streaming chat. on_text(kind, piece, state) may return True to abort the generation early.

    Returns dict(content, reasoning, tool_calls, finish, timings, wall, aborted, n_chunks).
    """
    p = _payload(messages, max_tokens, sampler, effort, extra)
    p["stream"] = True
    p["stream_options"] = {"include_usage": True}
    req = urllib.request.Request(BASE + "/v1/chat/completions", data=json.dumps(p).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    out = {"content": "", "reasoning": "", "tool_calls": [], "finish": None, "timings": {}, "usage": {},
           "aborted": False, "n_chunks": 0, "t_first": None}
    state = {}
    with _opener.open(req, timeout=timeout) as r:
        for raw in r:
            line = raw.decode("utf-8", errors="replace").strip()
            if not line.startswith("data:"):
                continue
            body = line[5:].strip()
            if body == "[DONE]":
                break
            try:
                ev = json.loads(body)
            except Exception:
                continue
            if ev.get("timings"):
                out["timings"] = ev["timings"]
            if ev.get("usage"):
                out["usage"] = ev["usage"]
            for ch in ev.get("choices", []):
                d = ch.get("delta", {})
                if ch.get("finish_reason"):
                    out["finish"] = ch["finish_reason"]
                for kind, key in (("reasoning", "reasoning_content"), ("content", "content")):
                    piece = d.get(key)
                    if piece:
                        if out["t_first"] is None:
                            out["t_first"] = time.time() - t0
                        out[kind] += piece
                        out["n_chunks"] += 1
                        if on_text and on_text(kind, piece, state):
                            out["aborted"] = True
                for tc in d.get("tool_calls") or []:
                    out["tool_calls"].append(tc)
            if out["aborted"]:
                break
    out["wall"] = time.time() - t0
    return out


def tokenize(text):
    return http_json("/tokenize", {"content": text}, timeout=600)["tokens"]


# ---------------------------------------------------------- loop detection

_WORD = re.compile(r"\w+|[^\w\s]", re.UNICODE)


def words(text):
    return _WORD.findall(text.lower())


def find_tail_loop(seq, min_period=6, max_period=400, min_repeats=3, min_span=60):
    """Return (period, repeats) if the tail of seq is one block repeated >= min_repeats times."""
    n = len(seq)
    for p in range(min_period, min(max_period, n // min_repeats) + 1):
        block = seq[n - p:]
        reps = 1
        while n - (reps + 1) * p >= 0 and seq[n - (reps + 1) * p:n - reps * p] == block:
            reps += 1
        if reps >= min_repeats and reps * p >= min_span:
            return p, reps
    return None


def dup_sentence_ratio(text, last=40, min_len=25):
    """Share of the last `last` sentences that already occurred earlier in the text (exact, normalised)."""
    sents = [re.sub(r"\s+", " ", s).strip().lower() for s in re.split(r"(?<=[.!?\n])\s+", text)]
    sents = [s for s in sents if len(s) >= min_len]
    if len(sents) < 8:
        return 0.0
    tail_s = sents[-last:]
    start = len(sents) - len(tail_s)
    dup = 0
    for i, s in enumerate(tail_s):
        if s in sents[:start + i]:
            dup += 1
    return dup / len(tail_s)


def compress_ratio(text, last_chars=3000):
    """zlib ratio of the tail: ~0.35-0.5 for normal prose, < 0.15 for degenerate repetition."""
    t = text[-last_chars:].encode("utf-8")
    if len(t) < 400:
        return 1.0
    return len(zlib.compress(t, 9)) / len(t)


def loop_report(text):
    seq = words(text)
    tl = find_tail_loop(seq)
    dup = dup_sentence_ratio(text)
    cr = compress_ratio(text)
    looping = bool(tl) or dup >= 0.5 or cr < 0.12
    return {"looping": looping, "tail_loop": tl, "dup_sent": round(dup, 3), "zratio": round(cr, 3),
            "n_words": len(seq)}


def save_json(name, obj):
    os.makedirs(RESULTS, exist_ok=True)
    path = os.path.join(RESULTS, name)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    return path
