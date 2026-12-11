"""Read access to the bundle's parts library (library/index.sqlite)."""
from __future__ import annotations

import json
import sqlite3
import threading
from functools import lru_cache
from pathlib import Path


class LibraryError(LookupError):
    pass


_local = threading.local()


def _db(bundle: Path) -> tuple[sqlite3.Connection, int]:
    p = Path(bundle) / "library" / "index.sqlite"
    try:
        mt = p.stat().st_mtime_ns
    except FileNotFoundError:
        raise LibraryError(f"no asset index at {p}") from None
    conns = getattr(_local, "conns", None)
    if conns is None:
        conns = _local.conns = {}
    hit = conns.get(str(p))
    if hit and hit[1] == mt:
        return hit[0], mt
    if hit:
        hit[0].close()
    con = sqlite3.connect(f"file:{p}?mode=ro", uri=True, check_same_thread=False)
    if "mid_mm" not in {r[1] for r in con.execute("pragma table_info(assets)")}:
        con.close()
        raise LibraryError(f"the asset index {p} is older than this vector-env")
    conns[str(p)] = (con, mt)
    return con, mt


@lru_cache(4096)
def _row(path: str, mtime: int, aid: str) -> dict | None:
    con, _ = _db(Path(path))
    r = con.execute("select row from assets where id = ?", (aid,)).fetchone()
    return json.loads(r[0]) if r else None


def get(bundle: Path, aid: str) -> dict | None:
    _, mt = _db(bundle)
    return _row(str(bundle), mt, str(aid))


def ids(bundle: Path, size_mm, mid_mm: float, thin_mm, mass) -> tuple[str, ...]:
    """Ids of the parts whose largest side is within size_mm [lo, hi], second side at least mid_mm, smallest side
    within thin_mm (a number: at least; or [lo, hi]) and mass within mass [lo, hi] (kg), sorted by id."""
    _, mt = _db(bundle)
    thin = [float(thin_mm), None] if not isinstance(thin_mm, (list, tuple)) else [float(v) for v in thin_mm]
    return _ids(str(bundle), mt, float(size_mm[0]), float(size_mm[1]), float(mid_mm), thin[0],
                thin[1] if thin[1] is not None else float("inf"), float(mass[0]), float(mass[1]))


@lru_cache(maxsize=32)
def _ids(bundle: str, mtime: int, s_lo: float, s_hi: float, mid: float, t_lo: float, t_hi: float, m_lo: float,
         m_hi: float) -> tuple[str, ...]:
    con, _ = _db(Path(bundle))
    rows = con.execute("select id, json_extract(row, '$.extents_m') from assets where size_mm between ? and ? and "
                       "mid_mm >= ? and mass between ? and ? order by id", (s_lo, s_hi, mid, m_lo, m_hi)).fetchall()
    out = []
    for aid, ext in rows:
        e = sorted(float(v) for v in json.loads(ext))
        if t_lo <= e[0] * 1000 <= t_hi:
            out.append(aid)
    return tuple(out)
