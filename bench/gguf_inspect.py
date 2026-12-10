"""Minimal GGUF header reader (no dependencies).

Works on partially downloaded files as long as the header is complete, and does
not care about unknown tensor types (NVFP4 etc.).

Usage: python gguf_inspect.py model.gguf [--tensors] [--template out.jinja] [--json out.json]
"""
import json
import struct
import sys

T_U8, T_I8, T_U16, T_I16, T_U32, T_I32, T_F32, T_BOOL, T_STR, T_ARR, T_U64, T_I64, T_F64 = range(13)
SCALAR = {
    T_U8: "<B", T_I8: "<b", T_U16: "<H", T_I16: "<h", T_U32: "<I", T_I32: "<i",
    T_F32: "<f", T_BOOL: "<?", T_U64: "<Q", T_I64: "<q", T_F64: "<d",
}


class Reader:
    def __init__(self, f):
        self.f = f

    def raw(self, n):
        b = self.f.read(n)
        if len(b) != n:
            raise EOFError("header truncated")
        return b

    def scalar(self, t):
        fmt = SCALAR[t]
        return struct.unpack(fmt, self.raw(struct.calcsize(fmt)))[0]

    def string(self):
        n = self.scalar(T_U64)
        return self.raw(n).decode("utf-8", errors="replace")

    def value(self, t):
        if t == T_STR:
            return self.string()
        if t == T_ARR:
            et = self.scalar(T_U32)
            n = self.scalar(T_U64)
            if et in SCALAR:
                fmt = SCALAR[et]
                size = struct.calcsize(fmt)
                data = self.raw(size * n)
                return list(struct.unpack("<%d%s" % (n, fmt[1]), data))
            return [self.value(et) for _ in range(n)]
        return self.scalar(t)


def read_gguf(path):
    with open(path, "rb") as f:
        r = Reader(f)
        magic = r.raw(4)
        if magic != b"GGUF":
            raise ValueError("not a GGUF file: %r" % magic)
        version = r.scalar(T_U32)
        n_tensors = r.scalar(T_U64)
        n_kv = r.scalar(T_U64)
        meta = {}
        for _ in range(n_kv):
            key = r.string()
            t = r.scalar(T_U32)
            meta[key] = r.value(t)
        tensors = []
        for _ in range(n_tensors):
            name = r.string()
            nd = r.scalar(T_U32)
            dims = [r.scalar(T_U64) for _ in range(nd)]
            ttype = r.scalar(T_U32)
            offset = r.scalar(T_U64)
            tensors.append({"name": name, "dims": dims, "type": ttype, "offset": offset})
        align = meta.get("general.alignment", 32)
        pos = f.tell()
        data_start = (pos + align - 1) // align * align
    return {"version": version, "meta": meta, "tensors": tensors, "data_start": data_start}


def short(v, limit=160):
    if isinstance(v, list):
        if len(v) > 12:
            return "[%d items] %s ..." % (len(v), json.dumps(v[:6], ensure_ascii=False)[:limit])
        return json.dumps(v, ensure_ascii=False)[:limit]
    s = str(v)
    return s if len(s) <= limit else s[:limit] + " ...(%d chars)" % len(s)


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    path = sys.argv[1]
    g = read_gguf(path)
    print("GGUF v%d | %d kv | %d tensors | data starts at %d" % (
        g["version"], len(g["meta"]), len(g["tensors"]), g["data_start"]))
    for k, v in g["meta"].items():
        print("%-58s %s" % (k, short(v)))
    if "--template" in sys.argv:
        out = sys.argv[sys.argv.index("--template") + 1]
        with open(out, "w", encoding="utf-8") as f:
            f.write(g["meta"].get("tokenizer.chat_template", ""))
        print("template ->", out)
    if "--tensors" in sys.argv:
        print("\n-- tensors --")
        for t in g["tensors"]:
            print("%-56s type=%-3d %s off=%d" % (t["name"], t["type"], t["dims"], t["offset"]))
    if "--json" in sys.argv:
        out = sys.argv[sys.argv.index("--json") + 1]
        slim = {k: (v if not (isinstance(v, list) and len(v) > 64) else "[%d items]" % len(v))
                for k, v in g["meta"].items()}
        with open(out, "w", encoding="utf-8") as f:
            json.dump({"meta": slim, "tensors": g["tensors"], "data_start": g["data_start"]}, f,
                      ensure_ascii=False, indent=1)
        print("json ->", out)


if __name__ == "__main__":
    main()
