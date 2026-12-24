"""The replay verifier of clutter-push logs: Node processes running js/skills/clutter-push/bin/verifier.mjs."""
from __future__ import annotations

import base64
import os
import queue
import struct
import threading
from pathlib import Path

from . import assets
from .node import NodeProc

FORMAT = "vector-verify/1"
CHAIN_FORMAT = "vector-console/1"
CTRL = 7
FNV_OFFSET = 0xCBF29CE484222325
FNV_PRIME = 0x100000001B3
MASK = 0xFFFFFFFFFFFFFFFF
SCENE_KEYS = ("scene_id", "xml", "meta", "checkpoint", "state_hash", "target")


class VerifyError(RuntimeError):
    pass


def fnv1a64(data: bytes, h: int = FNV_OFFSET) -> int:
    for b in data:
        h = ((h ^ b) * FNV_PRIME) & MASK
    return h


def _hex(h: int) -> str:
    return f"{h:016x}"


def row_bytes(rows) -> bytes:
    if isinstance(rows, (bytes, bytearray)):
        b = bytes(rows)
    elif isinstance(rows, str):
        b = base64.b64decode(rows, validate=True)
    else:
        flat = [float(x) for r in rows for x in r] if rows and isinstance(rows[0], (list, tuple)) else [float(x) for x in rows]
        b = struct.pack(f"<{len(flat)}d", *flat)
    if len(b) % (8 * CTRL):
        raise VerifyError(f"rows of {len(b)} bytes are not whole rows of {CTRL} float64")
    vals = struct.unpack(f"<{len(b) // 8}d", b)
    if any(v != v or v in (float("inf"), float("-inf")) for v in vals):
        raise VerifyError("rows hold a non-finite value")
    return struct.pack(f"<{len(vals)}d", *(v + 0.0 for v in vals))


def rows_hash(rows, h: str | None = None) -> str:
    return _hex(fnv1a64(row_bytes(rows), int(h, 16) if h else FNV_OFFSET))


def chain_seed(nonce: str, session: str, scene_id: str) -> str:
    return _hex(fnv1a64(f"{CHAIN_FORMAT}:{nonce}:{session}:{scene_id}".encode()))


def chain_next(prev: str, k: int, a: int, b: int, sh: str, rows) -> str:
    return _hex(fnv1a64(row_bytes(rows), fnv1a64(f"{prev}:{int(k)}:{int(a)}:{int(b)}:{sh}:".encode())))


class Workers:
    def __init__(self, size: int | None = None, bundle: Path | None = None):
        self.size = max(1, int(size or os.environ.get("VECTOR_ENV_VERIFIERS") or 1))
        self.bundle = bundle
        self.free: queue.Queue = queue.Queue()
        self.made = 0
        self.lock = threading.Lock()
        self.all: list[NodeProc] = []

    def _take(self) -> NodeProc:
        try:
            return self.free.get_nowait()
        except queue.Empty:
            pass
        with self.lock:
            if self.made < self.size:
                self.made += 1
                p = NodeProc("verifier.mjs", self.bundle or assets.resolve())
                self.all.append(p)
                return p
        return self.free.get()

    def call(self, msg: dict, timeout: float | None = 120) -> dict:
        p = self._take()
        try:
            r = p.call(msg, timeout=timeout)
        finally:
            self.free.put(p)
        r.pop("id", None)
        return r

    def close(self) -> None:
        for p in self.all:
            p.close()


_workers: Workers | None = None
_by_bundle: dict[str, Workers] = {}
_workers_lock = threading.Lock()


def workers(bundle=None) -> Workers:
    """The verifier processes of the env.yaml bundle (bundle=None), or of another bundle folder: one set
    per bundle folder."""
    global _workers
    if bundle is None:
        with _workers_lock:
            if _workers is None:
                _workers = Workers()
            return _workers
    d = assets.resolve(bundle)
    with _workers_lock:
        if str(d) not in _by_bundle:
            _by_bundle[str(d)] = Workers(bundle=d)
        return _by_bundle[str(d)]


def reset(p: Workers | None = None) -> None:
    global _workers
    with _workers_lock:
        old, _workers = _workers, p
        held = list(_by_bundle.values())
        _by_bundle.clear()
    if old is not None and old is not p:
        old.close()
    for w in held:
        w.close()


def _wire(scene: dict) -> dict:
    missing = [k for k in SCENE_KEYS if k != "scene_id" and k not in scene]
    if missing:
        raise VerifyError(f"the scene lacks {', '.join(missing)}")
    return {k: scene.get(k) for k in SCENE_KEYS}


def _b64(rows) -> str:
    return base64.b64encode(row_bytes(rows)).decode()


def verify(scene: dict, rows, *, time_limit_s: float | None = None, hold: bool = False, claim: dict | None = None,
           every: int = 1, marks: bool = False, timeout: float | None = 120, bundle=None, teleop: dict | None = None) -> dict:
    """Replays `rows` on the scene and checks `claim` (vector-verify/1). Without time_limit_s the scene's own
    (meta.config.rules.try_s)."""
    msg = {"op": "verify", "scene": _wire(scene), "rows": _b64(rows),
           "time_limit_s": None if time_limit_s is None else float(time_limit_s),
           "hold": bool(hold), "every": int(every), "marks": bool(marks)}
    if claim:
        msg["claim"] = claim
    if teleop:
        msg["teleop"] = teleop
    return workers(bundle).call(msg, timeout=timeout)


def probe(scene: dict, ticks: int = 40, every: int = 5, bundle=None) -> dict:
    r = workers(bundle).call({"op": "probe", "scene": _wire(scene), "ticks": int(ticks), "every": int(every)})
    if not r.get("ok"):
        raise VerifyError(r.get("detail") or r.get("reason") or "probe failed")
    r.pop("ok", None)
    return r


def prepare(scene: dict, bundle=None) -> bool:
    return bool(workers(bundle).call({"op": "prepare", "scene": _wire(scene)}).get("ok"))


def pin(bundle=None) -> dict:
    return workers(bundle).call({"op": "pin"})
