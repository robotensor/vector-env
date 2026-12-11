"""Finding the asset bundle (the same bundle and cache as the other skills; this skill does not download it)."""
from __future__ import annotations

import hashlib
import json
import os
import re
from functools import lru_cache
from pathlib import Path

from .settings import ROOT, env_config

MANIFEST = "assets.json"
VERSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
MISSING = ("no asset bundle: set VECTOR_ENV_BUNDLE to a bundle folder, or run "
           "VECTOR_ENV_ASSETS_SOURCE=<hf://repo or pack folder> vector-env --skill bin-picking assets pull "
           "(it fills VECTOR_ENV_CACHE, default ~/.cache/vector-env/assets/<version>)")


class AssetsError(RuntimeError):
    pass


def check_version(version) -> str:
    v = str(version or "")
    if not VERSION.match(v) or ".." in v:
        raise AssetsError(f"bad asset version {v[:80]!r}: letters, digits, '.', '_' and '-' only, starting with a letter or digit")
    return v


def pinned() -> dict:
    a = env_config().get("assets") or {}
    return {"version": os.environ.get("VECTOR_ENV_ASSETS_VERSION") or a.get("version"),
            "sha256": os.environ.get("VECTOR_ENV_ASSETS_SHA256") or a.get("sha256")}


def cache_root() -> Path:
    p = os.environ.get("VECTOR_ENV_CACHE")
    return Path(p).expanduser() if p else Path.home() / ".cache" / "vector-env" / "assets"


def local_dir() -> Path | None:
    p = os.environ.get("VECTOR_ENV_BUNDLE") or os.environ.get("VECTOR_SIM_BUNDLE")
    if p:
        return Path(p).expanduser().resolve()
    dev = ROOT / "bundle"
    if (dev / "manifest.json").is_file():
        return dev.resolve()
    return None


def bundle_dir() -> Path:
    d = local_dir()
    if d is not None:
        return d
    v = pinned()["version"]
    if not v:
        raise AssetsError(MISSING)
    return cache_root() / check_version(v)


def find() -> Path | None:
    try:
        d = bundle_dir()
    except AssetsError:
        return None
    return d if (d / "manifest.json").is_file() else None


def manifest_sha(bundle: Path) -> str | None:
    p = Path(bundle) / MANIFEST
    if not p.is_file():
        return None
    st = p.stat()
    return _sha_cached(str(p), st.st_mtime_ns, st.st_size)


@lru_cache(maxsize=16)
def _sha_cached(path: str, mtime_ns: int, size: int) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def resolve(bundle=None) -> Path:
    """The bundle folder: None (the env.yaml one, already in place), or a folder (str or Path) holding manifest.json."""
    if bundle is None:
        d = find()
        if d is None:
            raise AssetsError(MISSING)
        return d.resolve()
    p = Path(bundle).expanduser().resolve()
    if not (p / "manifest.json").is_file():
        raise AssetsError(f"{p} is not an asset bundle folder (no manifest.json)")
    return p


def info(bundle=None) -> dict:
    d = resolve(bundle)
    p = d / MANIFEST
    if not p.is_file():
        raise AssetsError(f"no {MANIFEST} in {d}")
    return {"version": json.loads(p.read_text())["version"], "sha256": manifest_sha(d)}
