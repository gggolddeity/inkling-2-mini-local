"""Start / stop llama-server with a named offload preset.

  python run_server.py --preset hyb4 --ctx 16384 [-- extra llama-server args]   (blocks until the server exits)
  python run_server.py --stop
"""
import argparse
import os
import subprocess
import sys

import common as c
from bench_speed import CONFIGS

PID = os.path.join(c.RESULTS, "server.pid")


def stop():
    if os.path.exists(PID):
        with open(PID) as f:
            pid = f.read().strip()
        subprocess.run(["taskkill", "/PID", pid, "/T", "/F"], capture_output=True)
        os.remove(PID)
        print("stopped", pid)
    else:
        print("no pid file")


def main():
    c.utf8_stdout()
    ap = argparse.ArgumentParser()
    ap.add_argument("--preset", default="gpu_attn")
    ap.add_argument("--ctx", type=int, default=16384)
    ap.add_argument("--model", default=None)
    ap.add_argument("--log", default="server.log")
    ap.add_argument("--stop", action="store_true")
    ap.add_argument("rest", nargs="*")
    a = ap.parse_args()
    if a.stop:
        return stop()
    if a.model:
        a.model = os.path.abspath(a.model)
    if c.server_alive():
        sys.exit("a server is already running on %s" % c.BASE)
    proc = c.start_server(CONFIGS[a.preset][0] + a.rest, ctx=a.ctx, log_name=a.log, model=a.model, wait=1800)
    if proc is None:
        print(c.tail(os.path.join(c.RESULTS, a.log), 40))
        sys.exit("server failed to start")
    with open(PID, "w") as f:
        f.write(str(proc.pid))
    gpu, tot = c.gpu_mem_mb()
    print("READY pid=%d load=%.0fs vram=%s/%s MiB" % (proc.pid, proc._load_s, gpu, tot), flush=True)
    proc.wait()


if __name__ == "__main__":
    main()
