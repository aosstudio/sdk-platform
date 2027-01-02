"""Fetch and validate the pinned build inputs."""

from base64 import b64decode
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import tarfile
from typing import Literal, NotRequired, TypedDict, cast

from build_common.fetch import fetch_verified, sha256_file

ROOT = Path(__file__).resolve().parents[1]
LOCKS = ROOT / "locks"
OUT = ROOT / "out"
CACHE = OUT / "inputs"
HOST_TRIPLET = "x86_64-linux-gnu"


class Input(TypedDict):
    url: str
    sha256: str
    license: str
    role: str
    overrides: NotRequired[list[str]]
    core_source: NotRequired[str]
    classes_sha256: NotRequired[str]
    format: NotRequired[Literal["gitiles-tree", "gitiles-text"]]


class Inputs(TypedDict):
    snapshots: dict[str, str]
    files: dict[str, Input]


class Lock(Inputs):
    version: str
    generated_notices: NotRequired[dict[str, str]]
    revision: int
    source_epoch: int
    android_version: str
    extension_level: str


COMMON = cast(Inputs, json.loads((LOCKS / "common.json").read_bytes()))
VERSION = os.environ.get("PLATFORM_VERSION", "37.0")
if VERSION not in {p.stem for p in LOCKS.glob("[0-9]*.json")}:
    raise ValueError(f"Unsupported SDK Platform version: {VERSION}")


def read_lock() -> Lock:
    lock = cast(Lock, json.loads((LOCKS / f"{VERSION}.json").read_bytes()))
    if lock["version"] != VERSION:
        raise ValueError(f"Incorrect lock for SDK Platform {VERSION}")
    if (
        COMMON["files"].keys() & lock["files"].keys()
        or COMMON["snapshots"].keys() & lock["snapshots"].keys()
    ):
        raise ValueError(f"Duplicate shared input in SDK Platform {VERSION} lock")
    lock["files"].update(COMMON["files"])
    lock["snapshots"].update(COMMON["snapshots"])
    return lock


def cached(name: str) -> Path:
    return CACHE / name if name in COMMON["files"] else CACHE / VERSION / name


def gitiles_tree_digest(path: Path) -> str:
    # Gitiles can change archive timestamps when serving the same tree.
    entries: dict[str, tuple[str, int, str]] = {}
    try:
        with tarfile.open(path) as archive:
            for entry in archive:
                if entry.name in entries:
                    raise ValueError(f"Duplicate source entry: {entry.name}")
                content = entry.linkname
                stream = archive.extractfile(entry) if entry.isfile() else None
                if stream is not None:
                    with stream:
                        content = sha256(stream.read()).hexdigest()
                entries[entry.name] = (entry.type.decode("ascii"), entry.mode, content)
    except (OSError, EOFError, tarfile.TarError):
        return ""
    return sha256(
        json.dumps(entries, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def fetch(name: str, spec: Input) -> None:
    if Path(name).name != name or name in (".", ".."):
        raise ValueError(f"Invalid input name: {name}")
    format = spec.get("format")
    fetch_verified(
        cached(name),
        spec["url"],
        spec["sha256"],
        checksum=gitiles_tree_digest if format == "gitiles-tree" else sha256_file,
        transform=b64decode if format == "gitiles-text" else None,
    )


def fetch_all(lock: Lock, *, include_verification: bool = False) -> None:
    CACHE.mkdir(parents=True, exist_ok=True)
    # Limit concurrent Gitiles requests, especially framework resources and stubs.
    with ThreadPoolExecutor(max_workers=2) as source_pool:
        with ThreadPoolExecutor(max_workers=6) as binary_pool:
            downloads = [
                (source_pool if "format" in spec else binary_pool).submit(
                    fetch, name, spec
                )
                for name, spec in lock["files"].items()
                if include_verification or spec["role"] != "verification"
            ]
            for download in downloads:
                download.result()


if __name__ == "__main__":
    fetch_all(read_lock(), include_verification=True)
