#!/usr/bin/env python3
"""Download everything needed to run Inkling 2 Mini locally and build the patched ("endfix") weights.

  python install.py                 llama.cpp (Windows + NVIDIA only) + NVFP4 GGUF (17.6 GB) + endfix patch
  python install.py --skip-llama    you already have llama-server (b12611 or newer) on PATH or in runtime/
  python install.py --no-endfix     keep only the upstream weights

Downloads are resumable and the GGUF is verified against the upstream SHA-256.
On Linux / macOS build llama.cpp yourself (https://github.com/ggml-org/llama.cpp, b12611+) and pass
`--llama-server /path/to/llama-server` to serve.py.
"""
import argparse
import hashlib
import os
import platform
import shutil
import subprocess
import sys
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
LLAMA_TAG = "b12835"
LLAMA_ZIP = "llama-%s-bin-win-cuda-12.4-x64.zip" % LLAMA_TAG
LLAMA_URL = "https://github.com/ggml-org/llama.cpp/releases/download/%s/%s" % (LLAMA_TAG, LLAMA_ZIP)
CUDART_ZIP = "cudart-llama-bin-win-cuda-12.4-x64.zip"
CUDART_URL = "https://github.com/ggml-org/llama.cpp/releases/download/%s/%s" % (LLAMA_TAG, CUDART_ZIP)
GGUF_NAME = "Inkling-2-Mini-NVFP4.gguf"
GGUF_URL = "https://huggingface.co/ggml-org/Inkling-2-Mini-GGUF/resolve/main/" + GGUF_NAME
GGUF_SIZE = 17627963488
GGUF_SHA = "d4fcaf47c7f3efbbe057bcf2e516076b7a517017308284b2032c92851edfbd37"
END_TOKEN_ROW = 200010          # <|end_message|>


def download(url, dest, expected_size=None):
    """Resumable download with a plain progress line."""
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    have = os.path.getsize(dest) if os.path.exists(dest) else 0
    if expected_size and have == expected_size:
        print("already downloaded:", dest)
        return
    req = urllib.request.Request(url, headers={"Range": "bytes=%d-" % have, "User-Agent": "inkling-install"})
    with urllib.request.urlopen(req, timeout=120) as r:
        if have and r.status != 206:
            have = 0                                  # server ignored the range: start over
        total = have + int(r.headers.get("Content-Length") or 0)
        with open(dest, "ab" if have else "wb") as f:
            done = have
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if total:
                    sys.stdout.write("\r%s: %.1f / %.1f MB (%.0f%%)" % (
                        os.path.basename(dest), done / 1e6, total / 1e6, 100.0 * done / total))
                    sys.stdout.flush()
    print()


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def install_llama():
    if platform.system() != "Windows":
        print("llama.cpp: no official CUDA build for this OS - build it yourself and use serve.py --llama-server")
        return
    target = os.path.join(ROOT, "runtime", "llama-" + LLAMA_TAG)
    if os.path.isfile(os.path.join(target, "llama-server.exe")):
        print("llama.cpp already installed:", target)
        return
    dl = os.path.join(ROOT, "runtime", "dl")
    for name, url in ((LLAMA_ZIP, LLAMA_URL), (CUDART_ZIP, CUDART_URL)):
        if name == CUDART_ZIP and shutil.which("nvcc"):
            continue                                  # CUDA 12 toolkit is installed: its runtime DLLs are used
        z = os.path.join(dl, name)
        download(url, z)
        with zipfile.ZipFile(z) as zf:
            zf.extractall(target)
    print("llama.cpp ->", target)


def install_model(make_endfix):
    models = os.path.join(ROOT, "models")
    gguf = os.path.join(models, GGUF_NAME)
    download(GGUF_URL, gguf, GGUF_SIZE)
    print("verifying SHA-256 (takes a minute)...")
    got = sha256(gguf)
    if got != GGUF_SHA:
        sys.exit("SHA-256 mismatch for %s:\n  got      %s\n  expected %s" % (gguf, got, GGUF_SHA))
    print("upstream weights verified:", gguf)
    if not make_endfix:
        return
    fixed = os.path.join(models, "Inkling-2-Mini-NVFP4-endfix.gguf")
    if os.path.isfile(fixed) and os.path.getsize(fixed) == GGUF_SIZE:
        print("patched weights already exist:", fixed)
        return
    print("copying to", fixed, "...")
    shutil.copyfile(gguf, fixed)
    subprocess.run([sys.executable, os.path.join(ROOT, "bench", "gguf_patch.py"), fixed, "add",
                    "--rows", str(END_TOKEN_ROW), "--vec", os.path.join(ROOT, "patches", "end_dir.json"),
                    "--alpha", "1.0", "--undo", os.path.join(models, "endfix.undo.json")], check=True)
    print("patched weights ->", fixed)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--skip-llama", action="store_true")
    ap.add_argument("--skip-model", action="store_true")
    ap.add_argument("--no-endfix", action="store_true")
    a = ap.parse_args()
    if not a.skip_llama:
        install_llama()
    if not a.skip_model:
        install_model(not a.no_endfix)
    print("\nDone. Start the server with:  python serve.py")


if __name__ == "__main__":
    main()
