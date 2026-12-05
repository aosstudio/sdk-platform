"""Fetch and validate the pinned build inputs."""

from base64 import b64decode
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from os import environ, uname
from pathlib import Path
import tarfile
from typing import Literal, NotRequired, TypedDict, cast

from build_common.fetch import fetch_verified, sha256_file

ROOT = Path(__file__).resolve().parents[1]
LOCK_PATH = ROOT / "locks" / "inputs.json"
OUT = ROOT / "out"
CACHE = OUT / "inputs"
HOST_TRIPLET = environ.get("HOST_TRIPLET", f"{uname().machine}-linux-gnu")


class Input(TypedDict):
    url: str
    sha256: str
    license: str
    role: str
    format: NotRequired[Literal["gitiles-tree", "gitiles-text"]]
    hosts: NotRequired[list[str]]


class Lock(TypedDict):
    version: str
    revision: int
    source_epoch: int
    android_version: str
    extension_level: str
    snapshots: dict[str, str]
    files: dict[str, Input]


def read_lock() -> Lock:
    return cast(Lock, json.loads(LOCK_PATH.read_bytes()))


def selected_files(lock: Lock) -> dict[str, Input]:
    return {
        name: entry
        for name, entry in lock["files"].items()
        if "hosts" not in entry or HOST_TRIPLET in entry["hosts"]
    }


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
        CACHE / name,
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
                for name, spec in selected_files(lock).items()
                if include_verification or spec["role"] != "verification"
            ]
            for download in downloads:
                download.result()


if __name__ == "__main__":
    fetch_all(read_lock(), include_verification=True)
