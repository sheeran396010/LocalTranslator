import json
import struct
import sys


def read_gguf(path: str, max_array: int = 4) -> dict:
    f = open(path, "rb")
    magic = f.read(4)
    assert magic == b"GGUF", magic
    version = struct.unpack("<I", f.read(4))[0]
    n_tensors = struct.unpack("<Q", f.read(8))[0]
    n_kv = struct.unpack("<Q", f.read(8))[0]

    def rs():
        n = struct.unpack("<Q", f.read(8))[0]
        return f.read(n).decode("utf-8", "replace")

    def rv(t):
        if t == 0:
            return f.read(1)[0]
        if t == 1:
            return struct.unpack("<b", f.read(1))[0]
        if t == 2:
            return struct.unpack("<H", f.read(2))[0]
        if t == 3:
            return struct.unpack("<h", f.read(2))[0]
        if t == 4:
            return struct.unpack("<I", f.read(4))[0]
        if t == 5:
            return struct.unpack("<i", f.read(4))[0]
        if t == 6:
            return struct.unpack("<f", f.read(4))[0]
        if t == 7:
            return bool(f.read(1)[0])
        if t == 8:
            return rs()
        if t == 9:
            et = struct.unpack("<I", f.read(4))[0]
            n = struct.unpack("<Q", f.read(8))[0]
            vals = [rv(et) for _ in range(min(n, max_array))]
            if n > max_array:
                for _ in range(n - max_array):
                    rv(et)
                vals.append(f"... <{n} items>")
            return vals
        if t == 10:
            return struct.unpack("<Q", f.read(8))[0]
        if t == 11:
            return struct.unpack("<q", f.read(8))[0]
        if t == 12:
            return struct.unpack("<d", f.read(8))[0]
        raise ValueError(f"bad kv type {t}")

    kv = {}
    for _ in range(n_kv):
        k = rs()
        t = struct.unpack("<I", f.read(4))[0]
        kv[k] = rv(t)
    f.close()
    return {"version": version, "n_tensors": n_tensors, "kv": kv}


if __name__ == "__main__":
    info = read_gguf(sys.argv[1])
    print("gguf version:", info["version"], " tensors:", info["n_tensors"])
    for k, v in info["kv"].items():
        if k in ("tokenizer.ggml.tokens", "tokenizer.ggml.merges",
                 "tokenizer.ggml.token_type", "tokenizer.ggml.scores"):
            print(f"{k} = <array len {len(v) if isinstance(v, list) else '?'}>")
            continue
        s = str(v)
        if len(s) > 600:
            s = s[:600] + " …"
        print(f"{k} = {s}")
