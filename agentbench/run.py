"""Run the agentic task pool against a local OpenAI-compatible model through an agent harness.

Everything that executes model-written commands runs inside a Docker container (image built from
agentbench/docker/Dockerfile); only the per-task workspace is mounted, and the final check runs in a second
container without network access.

  python agentbench/run.py --base-url http://host.docker.internal:8090/v1 --api-key-file api_key.txt
  python agentbench/run.py --tasks fix_failing_tests,log_analysis --tag quick --ctx 32768
  python agentbench/run.py --list

Results: agentbench/runs/<tag>/summary.json plus, per task, the workspace, harness events and check output.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import tasks as task_pool  # noqa: E402
import tasks_hard  # noqa: E402,F401  (appends the hard tier to task_pool.TASKS)

IMAGE = "inkling-agentbench:0.1"


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def keep_awake():
    """Ask Windows not to idle-sleep while this process lives (long runs otherwise stall when the PC sleeps)."""
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)   # CONTINUOUS | SYSTEM_REQUIRED
        except Exception:
            pass


def docker_path(p):
    """Host path in the form Docker Desktop accepts for bind mounts on every OS."""
    return os.path.abspath(p).replace("\\", "/")


def docker(args, timeout=None, inp=None, name=None):
    cmd = ["docker", "run", "--rm"] + (["--name", name] if name else []) + args
    env = dict(os.environ, MSYS_NO_PATHCONV="1")
    try:
        r = subprocess.run(cmd, input=inp, capture_output=True, timeout=timeout, env=env)
        return r.returncode, r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace"), False
    except subprocess.TimeoutExpired as e:
        if name:
            subprocess.run(["docker", "kill", name], capture_output=True)
        out = (e.stdout or b"").decode("utf-8", "replace")
        err = (e.stderr or b"").decode("utf-8", "replace")
        return -9, out, err, True


def ensure_image():
    r = subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True)
    if r.returncode != 0:
        log("building sandbox image", IMAGE)
        subprocess.run(["docker", "build", "-t", IMAGE, os.path.join(HERE, "docker")], check=True)


# ------------------------------------------------------------------ harness adapters

def dsh_command(a, ctx):
    """DeepSeek Harness, headless: one task from stdin, newline-delimited JSON events on stdout."""
    mounts = ["-v", docker_path(os.path.join(HERE, "dsh")) + ":/cfg:ro"]
    env = ["-e", "INKLING_BASE_URL=" + a.base_url, "-e", "INKLING_API_KEY=" + a.api_key,
           "-e", "INKLING_CTX=%d" % ctx, "-e", "INKLING_MAX_OUT=%d" % a.max_out]
    argv = ["dsh", "headless", "--patch", "/cfg/inkling.patch.yml", "--json",
            "--permission-mode", "danger-full-access", "--approval-policy", "never", "-"]
    return mounts, env, argv


HARNESSES = {"dsh": dsh_command}


def summarise_events(text):
    """Harness-agnostic digest of an NDJSON event stream: counts by type plus anything that looks like usage."""
    counts, tools, compactions, steps = {}, {}, 0, 0
    out_tokens, new_in_tokens, peak_ctx, end_reason, last_ctx = 0, 0, 0, None, 0
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except Exception:
            continue
        kind = str(ev.get("type") or ev.get("event") or ev.get("kind") or "?")
        counts[kind] = counts.get(kind, 0) + 1
        if kind == "tool_call":
            name = str(ev.get("tool"))
            tools[name] = tools.get(name, 0) + 1
        u = ev.get("usage")
        if isinstance(u, dict):                      # dsh: emitted once per model call (step_end)
            steps += 1
            out_tokens += int(u.get("outputTokens") or 0)
            new_in_tokens += int(u.get("inputTokens") or 0)
            total = int(u.get("totalTokens") or 0)
            if last_ctx and total < last_ctx * 0.97:   # the context shrank between two calls: it was compacted
                compactions += 1
            last_ctx = total
            peak_ctx = max(peak_ctx, total)
        if kind == "final":
            reason = ev.get("reason") or {}
            end_reason = reason.get("kind") if isinstance(reason, dict) else str(reason)
            if isinstance(reason, dict) and reason.get("error"):
                end_reason = "error: " + str(reason["error"].get("code") or reason["error"].get("message"))[:80]
    return {"model_calls": steps, "tool_calls": sum(tools.values()), "tools": tools, "compaction_events": compactions,
            "output_tokens": out_tokens, "fresh_input_tokens": new_in_tokens, "peak_context_tokens": peak_ctx,
            "end_reason": end_reason, "event_counts": counts}


# ------------------------------------------------------------------ one task

def force_rmtree(path):
    """rmtree that also removes read-only files (git objects on Windows)."""
    import stat

    def onerror(func, p, _exc):
        os.chmod(p, stat.S_IWRITE)
        func(p)
    shutil.rmtree(path, onerror=onerror)


def prepare(t, run_dir):
    """Fresh workspace with the task files; returns (task dir, workspace, docker mount args) or an error string."""
    tdir = os.path.join(run_dir, t["id"])
    ws = os.path.join(tdir, "work")
    if os.path.exists(tdir):
        force_rmtree(tdir)
    os.makedirs(ws)
    for rel, text in t["files"].items():
        p = os.path.join(ws, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    ws_mount = ["-v", docker_path(ws) + ":/work", "-w", "/work"]
    if t["setup_cmd"]:
        code, out, err, _ = docker(ws_mount + [IMAGE, "sh", "-c", t["setup_cmd"]], timeout=300)
        if code != 0:
            return tdir, ws, ws_mount, "setup failed: " + err[-300:]
    return tdir, ws, ws_mount, None


def run_check(t, tdir, ws_mount):
    """Run the hidden check in a container without network. Returns the verdict line."""
    chk_dir = os.path.join(tdir, "check")
    os.makedirs(chk_dir, exist_ok=True)
    with open(os.path.join(chk_dir, "check.py"), "w", encoding="utf-8", newline="\n") as f:
        f.write(t["check"])
    ccode, cout, cerr, _ = docker(["--network", "none"] + ws_mount + ["-v", docker_path(chk_dir) + ":/check:ro",
                                  IMAGE, "python3", "/check/check.py"], timeout=180)
    with open(os.path.join(tdir, "check.txt"), "w", encoding="utf-8") as f:
        f.write(cout + "\n--- stderr ---\n" + cerr)
    return (cout.strip().splitlines() or ["FAIL: no output " + cerr[-200:]])[-1]


def run_task(t, a, run_dir):
    tdir, ws, ws_mount, err = prepare(t, run_dir)
    if err:
        return {"id": t["id"], "category": t["category"], "passed": False, "error": err}
    mounts, env, argv = HARNESSES[a.harness](a, t["declared_ctx"] or a.ctx)
    t0 = time.time()
    code, out, err, timed_out = docker(["-i"] + ws_mount + mounts + env + a.docker_arg + [IMAGE] + argv,
                                       timeout=t["max_minutes"] * 60 * a.time_scale,
                                       inp=t["prompt"].encode("utf-8"), name="agentbench_" + t["id"])
    wall = time.time() - t0
    with open(os.path.join(tdir, "events.ndjson"), "w", encoding="utf-8") as f:
        f.write(out)
    with open(os.path.join(tdir, "stderr.txt"), "w", encoding="utf-8") as f:
        f.write(err)
    verdict = run_check(t, tdir, ws_mount)
    res = {"id": t["id"], "category": t["category"], "passed": verdict == "PASS", "verdict": verdict[:300],
           "wall_s": round(wall, 1), "timed_out": timed_out, "harness_exit": code}
    res.update(summarise_events(out))
    return res


def selftest(todo, run_dir):
    """No model involved: every check must fail on the untouched workspace and pass on the reference solution."""
    from solutions import SOLUTIONS
    bad = 0
    for t in todo:
        tdir, ws, ws_mount, err = prepare(t, run_dir)
        before = err or run_check(t, tdir, ws_mount)
        sol = SOLUTIONS.get(t["id"])
        if sol is None:
            after = "NO SOLUTION"
        else:
            code, out, serr, _ = docker(["-i"] + ws_mount + [IMAGE, "bash", "-e"], timeout=300, inp=sol.encode("utf-8"))
            after = run_check(t, tdir, ws_mount) if code == 0 else "solution script failed: " + serr[-200:]
        ok = before != "PASS" and after == "PASS"
        bad += 0 if ok else 1
        log("%-26s %s | untouched: %-45s | solved: %s" % (t["id"], "ok " if ok else "BAD", before[:45], after[:80]))
    print("selftest: %d/%d tasks verified" % (len(todo) - bad, len(todo)))
    return bad


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--harness", default="dsh", choices=sorted(HARNESSES))
    ap.add_argument("--base-url", default="http://host.docker.internal:8090/v1",
                    help="OpenAI-compatible endpoint as seen from inside the container")
    ap.add_argument("--api-key", default="")
    ap.add_argument("--api-key-file", default="")
    ap.add_argument("--ctx", type=int, default=16384, help="context window the server runs with (drives compaction)")
    ap.add_argument("--max-out", type=int, default=2048)
    ap.add_argument("--tasks", default="", help="comma-separated task ids (default: all)")
    ap.add_argument("--tier", default="all", choices=["all", "basic", "hard"])
    ap.add_argument("--tag", default=time.strftime("run-%Y%m%d-%H%M%S"))
    ap.add_argument("--time-scale", type=float, default=1.0, help="multiply every task's time budget")
    ap.add_argument("--docker-arg", action="append", default=[], help="extra argument for docker run (repeatable)")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--selftest", action="store_true", help="verify the task checks with the reference solutions")
    a = ap.parse_args()
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    if a.list:
        for t in task_pool.TASKS:
            print("%-26s %-6s %-10s %s" % (t["id"], t["tier"], t["category"], t["prompt"][:80]))
        return
    if a.api_key_file:
        with open(a.api_key_file, encoding="utf-8") as f:
            a.api_key = f.read().strip()
    a.api_key = a.api_key or "none"
    keep_awake()
    ensure_image()
    wanted = a.tasks.split(",") if a.tasks else None
    todo = [t for t in task_pool.TASKS if (t["id"] in wanted if wanted else
                                           not t["special"] and a.tier in ("all", t["tier"]))]
    run_dir = os.path.join(HERE, "runs", a.tag)
    os.makedirs(run_dir, exist_ok=True)
    if a.selftest:
        sys.exit(1 if selftest(todo, os.path.join(HERE, "runs", "_selftest")) else 0)
    rows = []
    for t in todo:
        log("task %-26s ..." % t["id"])
        r = run_task(t, a, run_dir)
        rows.append(r)
        log("     %-26s %s  %5.0fs  calls=%s tools=%s out_tok=%s peak_ctx=%s compactions=%s end=%s  %s" % (
            r["id"], "PASS" if r["passed"] else "FAIL", r.get("wall_s", 0), r.get("model_calls"),
            r.get("tool_calls"), r.get("output_tokens"), r.get("peak_context_tokens"), r.get("compaction_events"),
            r.get("end_reason"), "" if r["passed"] else r.get("verdict", r.get("error", ""))[:110]))
        summary = make_summary(rows, a)
        with open(os.path.join(run_dir, "summary.json"), "w", encoding="utf-8") as f:
            json.dump(summary, f, ensure_ascii=False, indent=1)
    print(json.dumps({k: v for k, v in summary.items() if k != "rows"}, ensure_ascii=False, indent=1))


def make_summary(rows, a):
    cats = {}
    for r in rows:
        c = cats.setdefault(r["category"], [0, 0])
        c[0] += int(r["passed"])
        c[1] += 1
    return {
        "tag": a.tag, "harness": a.harness, "base_url": a.base_url, "ctx": a.ctx,
        "score": "%d/%d" % (sum(r["passed"] for r in rows), len(rows)),
        "by_category": {k: "%d/%d" % tuple(v) for k, v in sorted(cats.items())},
        "timeouts": sum(1 for r in rows if r.get("timed_out")),
        "compactions": sum(r.get("compaction_events") or 0 for r in rows),
        "minutes": round(sum(r.get("wall_s", 0) for r in rows) / 60, 1),
        "avg_model_calls": round(sum(r.get("model_calls") or 0 for r in rows) / max(1, len(rows)), 1),
        "output_tokens": sum(r.get("output_tokens") or 0 for r in rows),
        "rows": rows,
    }


if __name__ == "__main__":
    main()
