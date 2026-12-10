"""In-place patcher for rows of a Q8_0 2-D tensor in a GGUF file (e.g. output.weight), with exact undo.

A Q8_0 tensor is stored as blocks of 32 weights: float16 scale d + 32 x int8 (34 bytes).
One vocabulary row of output.weight [n_embd=2304, n_vocab] is 72 blocks = 2448 bytes.

  python gguf_patch.py MODEL show   --tensor output.weight --rows 200010,200008
  python gguf_patch.py MODEL scale  --tensor output.weight --rows 200010 --factor 1.05 --undo undo.json
  python gguf_patch.py MODEL add    --tensor output.weight --rows 200010 --vec dir.json --alpha 0.5 --undo undo.json
  python gguf_patch.py MODEL restore --undo undo.json

`scale` multiplies the logit of the token by `factor` (exact: only the block scales change).
`add` adds alpha * vec to the row and re-quantises it (logit += alpha * <h, vec>).
"""
import argparse
import base64
import json
import math
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gguf_inspect  # noqa: E402

Q8_0 = 8
BLOCK = 34


def locate(path, tensor):
    g = gguf_inspect.read_gguf(path)
    for t in g["tensors"]:
        if t["name"] == tensor:
            if t["type"] != Q8_0 or len(t["dims"]) != 2:
                raise SystemExit("%s: type %d dims %s is not a 2-D Q8_0 tensor" % (tensor, t["type"], t["dims"]))
            n_cols, n_rows = t["dims"]
            if n_cols % 32:
                raise SystemExit("row length is not a multiple of 32")
            return g["data_start"] + t["offset"], n_cols, n_rows
    raise SystemExit("tensor %s not found" % tensor)


def row_span(base, n_cols, row):
    row_bytes = n_cols // 32 * BLOCK
    return base + row * row_bytes, row_bytes


def decode_row(buf):
    vals = []
    for b in range(len(buf) // BLOCK):
        d = struct.unpack_from("<e", buf, b * BLOCK)[0]
        qs = struct.unpack_from("<32b", buf, b * BLOCK + 2)
        vals.extend(d * q for q in qs)
    return vals


def encode_row(vals):
    out = bytearray()
    for b in range(len(vals) // 32):
        chunk = vals[b * 32:(b + 1) * 32]
        amax = max(abs(v) for v in chunk)
        d = amax / 127.0
        inv = 1.0 / d if d else 0.0
        out += struct.pack("<e", d)
        out += struct.pack("<32b", *[max(-127, min(127, int(round(v * inv)))) for v in chunk])
    return bytes(out)


def scale_row(buf, factor):
    out = bytearray(buf)
    for b in range(len(buf) // BLOCK):
        d = struct.unpack_from("<e", buf, b * BLOCK)[0]
        struct.pack_into("<e", out, b * BLOCK, d * factor)
    return bytes(out)


def norm(v):
    return math.sqrt(sum(x * x for x in v))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("model")
    ap.add_argument("op", choices=["show", "scale", "add", "restore"])
    ap.add_argument("--tensor", default="output.weight")
    ap.add_argument("--rows", default="")
    ap.add_argument("--factor", type=float, default=1.0)
    ap.add_argument("--vec", default="")
    ap.add_argument("--alpha", type=float, default=1.0)
    ap.add_argument("--undo", default="")
    a = ap.parse_args()

    if a.op == "restore":
        with open(a.undo, encoding="utf-8") as f:
            undo = json.load(f)
        with open(a.model, "r+b") as f:
            for rec in undo["records"]:
                f.seek(rec["offset"])
                f.write(base64.b64decode(rec["orig"]))
        print("restored %d rows" % len(undo["records"]))
        return

    base, n_cols, n_rows = locate(a.model, a.tensor)
    rows = [int(x) for x in a.rows.split(",") if x]
    vec = None
    if a.op == "add":
        with open(a.vec, encoding="utf-8") as f:
            vec = json.load(f)
        if len(vec) != n_cols:
            raise SystemExit("vector length %d != %d" % (len(vec), n_cols))
    undo = {"model": os.path.abspath(a.model), "tensor": a.tensor, "op": a.op, "factor": a.factor, "alpha": a.alpha,
            "records": []}
    mode = "rb" if a.op == "show" else "r+b"
    with open(a.model, mode) as f:
        for r in rows:
            if not 0 <= r < n_rows:
                raise SystemExit("row %d out of range" % r)
            off, nb = row_span(base, n_cols, r)
            f.seek(off)
            buf = f.read(nb)
            vals = decode_row(buf)
            if a.op == "show":
                print("row %d: offset %d, |w| = %.4f, mean = %.5f, max|w| = %.4f" % (
                    r, off, norm(vals), sum(vals) / len(vals), max(abs(v) for v in vals)))
                continue
            if a.op == "scale":
                new = scale_row(buf, a.factor)
            else:
                new = encode_row([v + a.alpha * u for v, u in zip(vals, vec)])
            undo["records"].append({"row": r, "offset": off, "orig": base64.b64encode(buf).decode("ascii")})
            f.seek(off)
            f.write(new)
            print("row %d: |w| %.4f -> %.4f" % (r, norm(vals), norm(decode_row(new))))
    if a.op != "show" and a.undo:
        with open(a.undo, "w", encoding="utf-8") as f:
            json.dump(undo, f)
        print("undo ->", a.undo)


if __name__ == "__main__":
    main()
