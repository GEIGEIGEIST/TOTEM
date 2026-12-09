"""Persistent state under data/. Every JSON write is atomic."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import secrets
import shutil
import tempfile
import threading
from pathlib import Path

SIDES = ("left", "right")
STOCK_ID = "stock"
STOCK_NAME = "Original firmware"
# The firmware shipped in the TOTEM hardware repo, per side.
STOCK_SHA256 = {
    "left": "36f4cf8a8679db49f63b2601a7dc3a70fa35727c7638a3bf4907a4e69cae4d96",
    "right": "eb09abd51e42d102b0ca9f37bea07de92400a5acc2a66247fed5a6b713cfb714",
}
_ID = re.compile(r"\A\d{8}-\d{6}-[0-9a-f]{6}\Z")


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def write_json(path: Path, value) -> None:
    write_atomic(path, json.dumps(value, indent=2).encode())


def read_json(path: Path):
    """The parsed file, or None if it is missing or unreadable."""
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return None


class Store:
    def __init__(self, data_dir: Path, stock_dir: Path):
        self.data = Path(data_dir)
        self.stock_dir = Path(stock_dir)
        self.builds_dir = self.data / "builds"
        self.builds_dir.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()

    # -- draft ---------------------------------------------------------------
    def load_draft(self):
        path = self.data / "draft.json"
        with self.lock:
            draft = read_json(path)
            if draft is None and path.exists():
                os.replace(path, self.data / "draft.corrupt.json")
            return draft

    def save_draft(self, config) -> None:
        with self.lock:
            write_json(self.data / "draft.json", config)

    # -- builds --------------------------------------------------------------
    def build_dir(self, build_id: str) -> Path:
        if not _ID.match(build_id):
            raise KeyError(build_id)
        return self.builds_dir / build_id

    def create(self, name: str, config) -> dict:
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        build_id = f"{stamp}-{secrets.token_hex(3)}"
        meta = {"id": build_id, "name": name, "firmwareName": name, "createdAt": now(),
                "status": "queued", "error": None,
                "flashed": {side: None for side in SIDES}, "sha256": {}}
        with self.lock:
            directory = self.build_dir(build_id)
            directory.mkdir(parents=True)
            write_json(directory / "config.json", config)
            write_json(directory / "build.json", meta)
        return meta

    def meta(self, build_id: str) -> dict:
        """Metadata of a user build. Raises KeyError if there is none."""
        value = read_json(self.build_dir(build_id) / "build.json")
        if not isinstance(value, dict):
            raise KeyError(build_id)
        return value

    def update(self, build_id: str, **changes) -> dict:
        with self.lock:
            meta = self.meta(build_id)
            meta.update(changes)
            write_json(self.build_dir(build_id) / "build.json", meta)
            return meta

    def delete(self, build_id: str) -> None:
        with self.lock:
            self.meta(build_id)
            shutil.rmtree(self.build_dir(build_id))

    def config(self, build_id: str):
        return read_json(self.build_dir(build_id) / "config.json")

    def log(self, build_id: str, limit: int = 100_000) -> str:
        try:
            with open(self.build_dir(build_id) / "log.txt", "rb") as handle:
                handle.seek(0, os.SEEK_END)
                handle.seek(max(0, handle.tell() - limit))
                return handle.read().decode("utf-8", "replace")
        except FileNotFoundError:
            return ""

    def append_log(self, build_id: str, line: str) -> None:
        with open(self.build_dir(build_id) / "log.txt", "a", encoding="utf-8", errors="replace") as handle:
            handle.write(line if line.endswith("\n") else line + "\n")

    def recover(self) -> None:
        """Fail builds that were interrupted by a server stop."""
        for meta in self._all():
            if meta.get("status") in ("queued", "building"):
                self.update(meta["id"], status="failed",
                            error="The server stopped while this version was building.")

    def _all(self) -> list[dict]:
        metas = []
        for directory in self.builds_dir.iterdir():
            if _ID.match(directory.name):
                try:
                    metas.append(self.meta(directory.name))
                except KeyError:
                    pass
        return metas

    # -- public views --------------------------------------------------------
    @staticmethod
    def public(meta: dict) -> dict:
        keys = ("id", "name", "firmwareName", "createdAt", "status", "error", "flashed")
        return {**{k: meta[k] for k in keys}, "stock": meta["id"] == STOCK_ID}

    def stock_meta(self) -> dict:
        paths = [self.stock_dir / f"{side}.uf2" for side in SIDES]
        missing = [p.name for p in paths if not p.is_file()]
        created = "1970-01-01T00:00:00.000Z"
        if not missing:
            created = dt.datetime.fromtimestamp(paths[0].stat().st_mtime, dt.timezone.utc) \
                .isoformat(timespec="milliseconds").replace("+00:00", "Z")
        flashed = self._state().get("stockFlashed", {})
        return {"id": STOCK_ID, "name": STOCK_NAME, "firmwareName": STOCK_NAME, "createdAt": created,
                "status": "failed" if missing else "succeeded",
                "error": f"Missing in firmware/stock: {', '.join(missing)}" if missing else None,
                "flashed": {side: flashed.get(side) for side in SIDES},
                "sha256": dict(STOCK_SHA256)}

    def any_meta(self, build_id: str) -> dict:
        return self.stock_meta() if build_id == STOCK_ID else self.meta(build_id)

    def uf2_path(self, build_id: str, side: str) -> Path:
        if side not in SIDES:
            raise KeyError(side)
        base = self.stock_dir if build_id == STOCK_ID else self.build_dir(build_id)
        return base / f"{side}.uf2"

    def list(self) -> list[dict]:
        with self.lock:
            metas = sorted(self._all(), key=lambda m: (m["createdAt"], m["id"]), reverse=True)
            return [self.public(m) for m in metas] + [self.public(self.stock_meta())]

    # -- flash history -------------------------------------------------------
    def _state(self) -> dict:
        value = read_json(self.data / "state.json")
        return value if isinstance(value, dict) else {}

    def record_flash(self, build_id: str, side: str) -> None:
        with self.lock:
            at = now()
            meta = self.any_meta(build_id)
            state = self._state()
            state.setdefault("lastFlashed", {})[side] = {
                "buildId": build_id, "name": meta["name"], "firmwareName": meta["firmwareName"], "at": at}
            if build_id == STOCK_ID:
                state.setdefault("stockFlashed", {})[side] = at
            else:
                flashed = dict(self.meta(build_id)["flashed"])
                flashed[side] = at
                self.update(build_id, flashed=flashed)
            write_json(self.data / "state.json", state)

    def record_unknown(self, side: str) -> None:
        """A flash failed part way: we no longer know what this half runs."""
        with self.lock:
            state = self._state()
            state.setdefault("lastFlashed", {})[side] = {
                "unknown": True, "buildId": None, "name": None, "firmwareName": None, "at": now()}
            write_json(self.data / "state.json", state)

    def name_taken(self, name: str, ignore: str | None = None) -> bool:
        """Whether a build that did not fail already uses this label or firmware name."""
        wanted = name.strip().casefold()
        with self.lock:
            metas = self._all() + [self.stock_meta()]
        return any(wanted in (m["name"].strip().casefold(), m["firmwareName"].strip().casefold())
                   for m in metas
                   if m["id"] != ignore and (m["status"] != "failed" or m["id"] == STOCK_ID))

    def last_flashed(self) -> dict:
        """What each half was last flashed with, using current version labels."""
        with self.lock:
            stored = self._state().get("lastFlashed", {})
            result = {}
            for side in SIDES:
                entry = stored.get(side)
                if entry and entry.get("buildId"):
                    try:
                        meta = self.any_meta(entry["buildId"])
                        entry = {**entry, "name": meta["name"], "firmwareName": meta["firmwareName"]}
                    except KeyError:  # deleted since: keep the names it had
                        entry = {"firmwareName": None, **entry}
                result[side] = entry
            return result
