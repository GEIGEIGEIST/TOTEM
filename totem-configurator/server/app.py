"""HTTP server: static files from web/ plus the JSON API described in SPEC.md."""
from __future__ import annotations

import json
import os
import re
import shutil
import socket
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from server.flash import FlashError, Flasher, check_uf2, sha256  # noqa: E402
from server.store import SIDES, STOCK_ID, Store, read_json, write_atomic  # noqa: E402

MAX_BODY = 256 * 1024
NAME = re.compile(r"\A[A-Za-z0-9 ._-]{1,32}\Z")
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
    ".json": "application/json", ".svg": "image/svg+xml", ".png": "image/png",
    ".ico": "image/x-icon", ".woff2": "font/woff2",
}


class ApiError(Exception):
    def __init__(self, status: int, message: str, details: list[str] | None = None):
        super().__init__(message)
        self.status, self.message, self.details = status, message, details


class Firmware:
    """The firmware/ package, imported on first use so the UI loads even if it fails."""

    root = ROOT / "firmware"
    stock_dir = root / "stock"
    presets_dir = root / "presets"
    catalog_path = root / "catalog.json"

    def validate(self, config) -> list[str]:
        from firmware import generator
        return generator.validate(config)

    def builder_status(self) -> dict:
        from firmware import builder
        return builder.builder_status()

    def build(self, config, version_name, out_dir, log) -> dict:
        from firmware import builder
        return builder.build(config, version_name, out_dir, log)


class App:
    def __init__(self, data_dir: Path, firmware=None, flasher: Flasher | None = None,
                 web_dir: Path = ROOT / "web", allowed_hosts=()):
        self.firmware = firmware or Firmware()
        self.flasher = flasher or Flasher()
        self.web_dir = Path(web_dir)
        self.store = Store(data_dir, self.firmware.stock_dir)
        self.allowed_hosts = LOCAL_HOSTS | {h.strip().strip("[]").lower() for h in allowed_hosts if h.strip()}
        self.build_lock = threading.Lock()
        self.flash_lock = threading.Lock()
        self.building: str | None = None
        self._status_cache: tuple[float, dict] | None = None

    # -- helpers -------------------------------------------------------------
    def builder_status(self, fresh: bool = False) -> dict:
        cached = self._status_cache
        if cached and not fresh and time.monotonic() - cached[0] < 3:
            return cached[1]
        try:
            status = self.firmware.builder_status()
        except Exception as exc:  # shown to the user instead of breaking the page
            status = {"ready": False, "mode": os.environ.get("TOTEM_BUILDER", "docker"),
                      "detail": f"Firmware builder unavailable: {exc}"}
        self._status_cache = (time.monotonic(), status)
        return status

    def check_config(self, config) -> None:
        if not isinstance(config, dict):
            raise ApiError(400, "The request needs a config object.")
        try:
            errors = self.firmware.validate(config)
        except ImportError as exc:
            raise ApiError(503, f"Firmware module unavailable: {exc}")
        except Exception as exc:
            raise ApiError(400, "The config could not be read.", [f"{type(exc).__name__}: {exc}"])
        if errors:
            raise ApiError(400, "The config has errors.", [str(e) for e in errors])

    @staticmethod
    def check_name(name) -> str:
        if not isinstance(name, str) or not NAME.match(name.strip()):
            raise ApiError(400, "Version names are 1 to 32 characters: letters, digits, spaces, . _ -")
        return name.strip()

    def check_name_free(self, name: str, ignore: str | None = None) -> None:
        if self.store.name_taken(name, ignore):
            raise ApiError(409, f'Another version is already called "{name}". Choose a different name.')

    def meta(self, build_id: str) -> dict:
        try:
            return self.store.any_meta(build_id)
        except KeyError:
            raise ApiError(404, "There is no such version.")

    # -- draft, presets ------------------------------------------------------
    def get_config(self) -> dict:
        config = self.store.load_draft()
        if config is None:
            preset = read_json(self.firmware.presets_dir / "current.json")
            if not preset:
                raise ApiError(503, "The preset for your current keymap is missing.")
            config = preset["config"]
        return {"config": config}

    def put_config(self, body: dict) -> dict:
        self.check_config(body.get("config"))
        self.store.save_draft(body["config"])
        return {"ok": True}

    def presets(self) -> list:
        presets = [read_json(p) for p in self.firmware.presets_dir.glob("*.json")]
        presets = [p for p in presets if isinstance(p, dict) and "id" in p and "config" in p]
        return sorted(presets, key=lambda p: (p["id"] != "current", p["id"]))

    def catalog(self) -> dict:
        catalog = read_json(self.firmware.catalog_path)
        if catalog is None:
            raise ApiError(503, "The keycode catalog is missing.")
        return catalog

    # -- builds --------------------------------------------------------------
    def get_build(self, build_id: str) -> dict:
        meta = self.meta(build_id)
        stock = build_id == STOCK_ID
        return {**self.store.public(meta),
                "log": "" if stock else self.store.log(build_id),
                "config": None if stock else self.store.config(build_id)}

    def start_build(self, body: dict) -> dict:
        name = self.check_name(body.get("name"))
        config = body.get("config")
        self.check_config(config)
        with self.build_lock:
            if self.building:
                raise ApiError(409, "A version is already building. Wait for it to finish.")
            status = self.builder_status(fresh=True)
            if not status.get("ready"):
                raise ApiError(503, status.get("detail") or "The firmware builder is not ready.")
            with self.store.lock:  # so a rename cannot take the name in between
                self.check_name_free(name)
                meta = self.store.create(name, config)
            self.building = meta["id"]
        public = self.store.public(meta)
        threading.Thread(target=self._run_build, args=(meta["id"], name, config), daemon=True).start()
        return public

    def _run_build(self, build_id: str, name: str, config: dict) -> None:
        result = {"status": "failed", "error": "The build stopped unexpectedly."}
        try:
            self.store.update(build_id, status="building")
            digests = self._compile(build_id, name, config)
            result = {"status": "succeeded", "error": None, "sha256": digests}
        except Exception as exc:
            result = {"status": "failed", "error": str(exc) or type(exc).__name__}
            if type(exc).__name__ != "BuildError":
                self.store.append_log(build_id, traceback.format_exc())
            self.store.append_log(build_id, f"Build failed: {result['error']}")
        finally:
            with self.build_lock:
                self.building = None
                self.store.update(build_id, **result)

    def _compile(self, build_id: str, name: str, config: dict) -> dict:
        directory = self.store.build_dir(build_id)
        out = directory / "out"
        out.mkdir(exist_ok=True)
        files = self.firmware.build(config, name, out, lambda line: self.store.append_log(build_id, str(line)))
        images = {}
        for side in SIDES:
            images[side] = Path(files[side]).read_bytes()
            check_uf2(images[side])
        # The left half is the split central and carries the keymap and host
        # connections, so its image is always the larger one.
        if len(images["left"]) <= len(images["right"]):
            raise FlashError("The left image is not larger than the right one; the halves look mixed up.")
        for side, data in images.items():
            write_atomic(directory / f"{side}.uf2", data)
        if (out / "totem.keymap").is_file():  # keep the generated source for reference
            os.replace(out / "totem.keymap", directory / "totem.keymap")
        shutil.rmtree(out, ignore_errors=True)
        return {side: sha256(data) for side, data in images.items()}

    def rename_build(self, build_id: str, body: dict) -> dict:
        self.meta(build_id)
        if build_id == STOCK_ID:
            raise ApiError(409, "The original firmware cannot be renamed.")
        name = self.check_name(body.get("name"))
        with self.store.lock:
            self.check_name_free(name, ignore=build_id)
            return self.store.public(self.store.update(build_id, name=name))

    def delete_build(self, build_id: str) -> dict:
        if build_id == STOCK_ID:
            raise ApiError(409, "The original firmware cannot be deleted.")
        if not self.flash_lock.acquire(blocking=False):
            raise ApiError(409, "Wait for flashing to finish.")
        try:
            if self.meta(build_id)["status"] in ("queued", "building"):
                raise ApiError(409, "This version is still building.")
            self.store.delete(build_id)
        finally:
            self.flash_lock.release()
        return {"ok": True}

    def restore_build(self, build_id: str) -> dict:
        self.meta(build_id)
        if build_id == STOCK_ID:
            raise ApiError(409, "The original firmware has no saved settings. Load the preset for it instead.")
        config = self.store.config(build_id)
        self.check_config(config)
        self.store.save_draft(config)
        return {"config": config}

    def download(self, build_id: str, side: str) -> tuple[bytes, str]:
        meta = self.meta(build_id)
        if meta["status"] != "succeeded":
            raise ApiError(409, "This version has no firmware files.")
        try:
            data = self.store.uf2_path(build_id, side).read_bytes()
        except OSError:
            raise ApiError(404, "The firmware file is missing.")
        label = re.sub(r"[^A-Za-z0-9._-]", "_", meta["name"])
        return data, f"totem_{side}_{label}.uf2"

    # -- flashing ------------------------------------------------------------
    def flash(self, build_id: str, body: dict) -> dict:
        side = body.get("side")
        if side not in SIDES:
            raise ApiError(400, 'Choose which half is connected: "left" or "right".')
        if not self.flash_lock.acquire(blocking=False):
            raise ApiError(409, "Another flash is in progress.")
        try:
            meta = self.meta(build_id)
            if meta["status"] != "succeeded":
                raise ApiError(409, "Only a successfully built version can be flashed.")
            try:
                data = self.store.uf2_path(build_id, side).read_bytes()
            except OSError:
                raise ApiError(409, f"The {side} firmware file is missing.")
            digests = meta.get("sha256", {})
            if sha256(data) != digests.get(side) or digests.get("left") == digests.get("right"):
                raise ApiError(409, f"The {side} firmware file does not match what was recorded for that half.")
            try:
                self.flasher.flash(data, f"totem_{side}.uf2")
            except FlashError as exc:
                if exc.wrote:
                    self.store.record_unknown(side)
                raise ApiError(409, str(exc))
            self.store.record_flash(build_id, side)
        finally:
            self.flash_lock.release()
        return {"ok": True, "lastFlashed": self.store.last_flashed()}


ID = r"([A-Za-z0-9-]+)"
ROUTES = [
    ("GET", r"/api/status", lambda app, body: {"builder": app.builder_status(),
                                               "lastFlashed": app.store.last_flashed()}),
    ("GET", r"/api/config", lambda app, body: app.get_config()),
    ("PUT", r"/api/config", lambda app, body: app.put_config(body)),
    ("GET", r"/api/presets", lambda app, body: app.presets()),
    ("GET", r"/api/catalog", lambda app, body: app.catalog()),
    ("GET", r"/api/device", lambda app, body: app.flasher.device()),
    ("GET", r"/api/builds", lambda app, body: app.store.list()),
    ("POST", r"/api/builds", lambda app, body: (202, app.start_build(body))),
    ("GET", rf"/api/builds/{ID}", lambda app, body, i: app.get_build(i)),
    ("PATCH", rf"/api/builds/{ID}", lambda app, body, i: app.rename_build(i, body)),
    ("DELETE", rf"/api/builds/{ID}", lambda app, body, i: app.delete_build(i)),
    ("POST", rf"/api/builds/{ID}/restore", lambda app, body, i: app.restore_build(i)),
    ("POST", rf"/api/builds/{ID}/flash", lambda app, body, i: app.flash(i, body)),
]
DOWNLOAD = re.compile(rf"\A/api/builds/{ID}/files/(left|right)\.uf2\Z")


class Handler(BaseHTTPRequestHandler):
    server_version = "TotemConfigurator"
    sys_version = ""
    timeout = 30

    @property
    def app(self) -> App:
        return self.server.app

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_PUT(self):
        self._handle("PUT")

    def do_PATCH(self):
        self._handle("PATCH")

    def do_DELETE(self):
        self._handle("DELETE")

    def _handle(self, method: str) -> None:
        try:
            self._check_host()
            path = urlsplit(self.path).path
            body = self._read_body() if method != "GET" else {}
            if path == "/api" or path.startswith("/api/"):
                self._api(method, path, body)
            elif method == "GET":
                self._static(path)
            else:
                raise ApiError(405, "Method not allowed.")
        except ApiError as exc:
            payload = {"error": exc.message}
            if exc.details:
                payload["details"] = exc.details
            self._json(exc.status, payload)
        except (BrokenPipeError, ConnectionResetError, socket.timeout):
            pass
        except Exception as exc:
            traceback.print_exc()
            self._json(500, {"error": f"Server error: {type(exc).__name__}"})

    def _check_host(self) -> None:
        """Refuse unknown Host headers, which blocks DNS rebinding."""
        host = self.headers.get("Host", "")
        try:
            name = urlsplit("//" + host).hostname
        except ValueError:
            name = None
        if name not in self.app.allowed_hosts:
            raise ApiError(403, "This host name is not allowed. Add it to TOTEM_ALLOWED_HOSTS.")

    def _read_body(self) -> dict:
        content_type = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
        if content_type != "application/json":
            raise ApiError(415, "Send Content-Type: application/json.")
        origin = self.headers.get("Origin")
        if origin and urlsplit(origin).netloc.lower() != self.headers.get("Host", "").lower():
            raise ApiError(403, "Cross-site requests are not allowed.")
        if self.headers.get("Transfer-Encoding"):
            raise ApiError(411, "Send a Content-Length.")
        length = self.headers.get("Content-Length", "0")
        if not (length.isascii() and length.isdigit()):
            raise ApiError(400, "Invalid Content-Length.")
        if int(length) > MAX_BODY:
            raise ApiError(413, "The request is too large.")
        raw = self.rfile.read(int(length))
        if not raw:
            return {}
        try:
            body = json.loads(raw)
        except (ValueError, RecursionError):
            raise ApiError(400, "The request is not valid JSON.")
        if not isinstance(body, dict):
            raise ApiError(400, "The request must be a JSON object.")
        return body

    def _api(self, method: str, path: str, body: dict) -> None:
        match = DOWNLOAD.match(path)
        if match and method == "GET":
            data, filename = self.app.download(*match.groups())
            self._send(200, data, "application/octet-stream",
                       {"Content-Disposition": f'attachment; filename="{filename}"'})
            return
        known = bool(match)
        for route_method, pattern, action in ROUTES:
            found = re.fullmatch(pattern, path)
            if not found:
                continue
            known = True
            if route_method == method:
                result = action(self.app, body, *found.groups())
                status, payload = result if isinstance(result, tuple) else (200, result)
                self._json(status, payload)
                return
        raise ApiError(405 if known else 404, "Method not allowed." if known else "Not found.")

    def _static(self, path: str) -> None:
        relative = unquote(path).lstrip("/") or "index.html"
        parts = relative.split("/")
        if "\0" in relative or "\\" in relative or any(p.startswith(".") for p in parts):
            raise ApiError(404, "Not found.")
        root = self.app.web_dir.resolve()
        try:
            target = (root / relative).resolve()
            if not target.is_relative_to(root) or not target.is_file():
                raise ApiError(404, "Not found.")
            data = target.read_bytes()
        except OSError:
            raise ApiError(404, "Not found.")
        self._send(200, data, CONTENT_TYPES.get(target.suffix.lower(), "application/octet-stream"))

    def _json(self, status: int, payload) -> None:
        self._send(status, json.dumps(payload).encode(), "application/json")

    def _send(self, status: int, data: bytes, content_type: str, extra: dict | None = None) -> None:
        try:
            self.send_response(status)
            headers = {"Content-Type": content_type, "Content-Length": str(len(data)),
                       "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                       "X-Frame-Options": "DENY", "Content-Security-Policy": "frame-ancestors 'none'",
                       **(extra or {})}
            for key, value in headers.items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def log_request(self, code="-", size="-"):
        # The UI polls constantly; only log changes and failures.
        if self.command != "GET" or str(getattr(code, "value", code)) >= "400":
            super().log_request(code, size)


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, app: App):
        if ":" in address[0]:
            self.address_family = socket.AF_INET6
        self.app = app
        super().__init__(address, Handler)


def main() -> None:
    host = os.environ.get("TOTEM_HOST", "127.0.0.1")
    port = int(os.environ.get("TOTEM_PORT", "8737"))
    allowed = os.environ.get("TOTEM_ALLOWED_HOSTS", "").split(",")
    if host not in ("0.0.0.0", "::"):
        allowed.append(host)
    app = App(Path(os.environ.get("TOTEM_DATA_DIR") or ROOT / "data"), allowed_hosts=allowed)
    # Bind first: a second copy must fail here, before it touches the running one's builds.
    server = Server((host, port), app)
    app.store.recover()
    shown = "localhost" if host in ("127.0.0.1", "0.0.0.0", "::") else host
    print(f"TOTEM Configurator: http://{shown}:{port}", flush=True)
    if host not in LOCAL_HOSTS:
        print("Warning: there is no authentication. Anyone who can reach this port can build and flash.",
              flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
