"""Server tests. They use stub firmware and a temporary directory as the "drive";
nothing here touches a real volume."""
import errno
import http.client
import json
import shutil
import struct
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from server import flash as flash_module
from server.app import App, Server
from server.flash import FlashError, Flasher, check_uf2
from server.store import Store

REAL_STOCK = Path(__file__).resolve().parents[2] / "firmware" / "stock"


def uf2(blocks=40, fill=0, family=0xADA52840, flags=0x2000, start=0x27000):
    image = b""
    for i in range(blocks):
        head = struct.pack("<8I", 0x0A324655, 0x9E5D5157, flags, start + i * 256, 256, i, blocks, family)
        image += head + bytes([fill]) * 476 + struct.pack("<I", 0x0AB16F30)
    return image


class BuildError(Exception):
    pass


class StubFirmware:
    def __init__(self, root: Path):
        self.stock_dir = root / "stock"
        self.presets_dir = root / "presets"
        self.catalog_path = root / "catalog.json"
        shutil.copytree(REAL_STOCK, self.stock_dir)
        self.presets_dir.mkdir()
        for preset in ("miryoku", "current"):
            (self.presets_dir / f"{preset}.json").write_text(
                json.dumps({"id": preset, "name": preset, "description": "", "config": {"from": preset}}))
        self.catalog_path.write_text(json.dumps({"groups": [], "mods": []}))
        self.ready = True
        self.fail = False
        self.images = {"left": uf2(48, 1), "right": uf2(40, 2)}
        self.gate = threading.Event()
        self.gate.set()

    def validate(self, config):
        return ["bad binding"] if config.get("bad") else []

    def builder_status(self):
        return {"ready": self.ready, "mode": "docker", "detail": "stub" if self.ready else "Docker is not running."}

    def build(self, config, version_name, out_dir, log):
        log(f"building {version_name}")
        self.gate.wait(5)
        paths = {}
        for side, data in self.images.items():
            paths[side] = out_dir / f"{side}.uf2"
            paths[side].write_bytes(data)
            if self.fail:
                raise BuildError("compile error")
        return paths


class Drive:
    """A fake bootloader drive that disappears once it has the whole file."""

    def __init__(self, root: Path, name="XIAO-SENSE", model="Seeed XIAO nRF52840", reboots=True):
        self.path = root / name
        self.path.mkdir(parents=True)
        (self.path / "INFO_UF2.TXT").write_text(
            f"UF2 Bootloader 0.6.1\nModel: {model}\nBoard-ID: {model.replace(' ', '_')}\n")
        self.reboots = reboots
        self.received = None

    def present(self, volume):
        if self.reboots and self.path.exists():
            files = list(self.path.glob("*.uf2"))
            if files:
                self.received = files[0].read_bytes()
                shutil.rmtree(self.path)
        return self.path.exists()


class Case(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.volumes = self.tmp / "Volumes"
        self.volumes.mkdir()

    def flasher(self, drive=None):
        present = drive.present if drive else flash_module._volume_present
        return Flasher([(self.volumes, 1)], reboot_timeout=0.2, poll=0.01, present=present)


class UF2Test(unittest.TestCase):
    def test_accepts_real_stock_files(self):
        for side in ("left", "right"):
            check_uf2((REAL_STOCK / f"{side}.uf2").read_bytes())

    def test_rejects_bad_images(self):
        good = uf2(4)
        bad = {"empty": b"", "truncated": good[:-512], "odd size": good[:-1],
               "other chip": uf2(4, family=0xE48BFF56), "no family": uf2(4, flags=0),
               "bootloader address": uf2(4, start=0xF4000), "softdevice address": uf2(4, start=0x1000),
               "bad magic": b"\0" + good[1:], "reordered": good[512:1024] + good[:512] + good[1024:]}
        for label, data in bad.items():
            with self.subTest(label), self.assertRaises(FlashError):
                check_uf2(data)


class FlashTest(Case):
    def test_flash_writes_whole_file_and_waits_for_reboot(self):
        drive = Drive(self.volumes)
        data = uf2()
        self.flasher(drive).flash(data, "totem_left.uf2")
        self.assertEqual(drive.received, data)

    def test_drive_that_does_not_restart_is_a_failure(self):
        drive = Drive(self.volumes, reboots=False)
        with self.assertRaisesRegex(FlashError, "did not restart"):
            self.flasher(drive).flash(uf2())

    def test_refuses_without_exactly_one_nrf52840_drive(self):
        with self.assertRaisesRegex(FlashError, "No bootloader"):
            self.flasher().flash(uf2())
        Drive(self.volumes, "RPI-RP2", model="Raspberry Pi RP2")
        (self.volumes / "USB STICK").mkdir()
        self.assertFalse(self.flasher().device()["connected"])
        Drive(self.volumes, "A")
        self.assertTrue(self.flasher().device()["connected"])
        Drive(self.volumes, "B")
        with self.assertRaisesRegex(FlashError, "2 bootloader"):
            self.flasher().flash(uf2())
        self.assertEqual(list(self.volumes.glob("*/*.uf2")), [])

    def test_symlinked_volume_is_ignored(self):
        drive = Drive(self.tmp / "elsewhere")
        (self.volumes / "link").symlink_to(drive.path)
        self.assertEqual(self.flasher().find(), [])

    def test_nested_linux_layout(self):
        Drive(self.volumes / "someone")
        self.assertEqual(self.flasher().find(), [])
        self.assertEqual(len(Flasher([(self.volumes, 2)]).find()), 1)

    # uf2(40) is 20480 bytes: 4 x 4096, then 3584, then the last block alone.
    def _fail_on_chunk(self, drive, failing, vanish, code=errno.EIO):
        real = Flasher._write_chunk
        sizes = []

        def write(fd, chunk, progress):
            sizes.append(len(chunk))
            if len(sizes) == failing:
                if vanish:
                    shutil.rmtree(drive.path)
                raise OSError(code, "device gone")
            real(fd, chunk, progress)

        flasher = self.flasher()
        flasher._write_chunk = write
        try:
            flasher.flash(uf2(40))
        finally:
            self.sizes = sizes

    def test_unmount_on_last_block_is_success(self):
        self._fail_on_chunk(Drive(self.volumes), failing=6, vanish=True)
        self.assertEqual(self.sizes, [4096] * 4 + [3584, 512])

    def test_unmount_before_last_block_is_failure(self):
        for failing, confirmed in ((3, 8192), (5, 16384)):
            with self.subTest(failing), self.assertRaisesRegex(FlashError, f"after {confirmed} of 20480") as caught:
                self._fail_on_chunk(Drive(self.volumes, f"X{failing}"), failing, vanish=True)
            self.assertTrue(caught.exception.wrote)

    def test_error_before_any_write_leaves_wrote_false(self):
        with self.assertRaises(FlashError) as caught:
            self._fail_on_chunk(Drive(self.volumes), failing=1, vanish=False)
        self.assertFalse(caught.exception.wrote)

    def test_error_on_last_block_with_drive_still_there_is_failure(self):
        with self.assertRaisesRegex(FlashError, "failed after") as caught:
            self._fail_on_chunk(Drive(self.volumes), failing=6, vanish=False)
        self.assertTrue(caught.exception.wrote)

    def test_single_block_image(self):
        drive = Drive(self.volumes)
        self.flasher(drive).flash(uf2(1))
        self.assertEqual(drive.received, uf2(1))

    def test_requires_a_xiao(self):
        Drive(self.volumes, "NICENANO", model="nice!nano nRF52840")
        device = self.flasher().device()
        self.assertFalse(device["connected"])
        self.assertIn("nice!nano", device["detail"])
        self.assertIn("not a XIAO", device["detail"])
        with self.assertRaisesRegex(FlashError, "not a XIAO"):
            self.flasher().flash(uf2())
        drive = Drive(self.volumes, "XIAO-BOOT")
        (drive.path / "INFO_UF2.TXT").write_text("Model: Seeed board\nBoard-ID: nRF52840-SeeedXiao-v1\n")
        device = self.flasher().device()
        self.assertTrue(device["connected"])
        self.assertIn("Seeed board", device["detail"])

    def test_unreadable_info_file_explains_permissions(self):
        drive = Drive(self.volumes)
        real_open = open

        def deny(path, *args, **kwargs):
            if Path(path).name == "INFO_UF2.TXT":
                raise PermissionError(errno.EPERM, "Operation not permitted")
            return real_open(path, *args, **kwargs)

        for target in ("builtins.open", "server.flash.os.lstat"):
            with self.subTest(target):
                fake = deny
                if target.endswith("lstat"):
                    fake = mock.Mock(side_effect=PermissionError(errno.EPERM, "no"))
                with mock.patch(target, fake):
                    device = self.flasher().device()
                    with self.assertRaisesRegex(FlashError, "Removable Volumes"):
                        self.flasher().flash(uf2())
                self.assertIn("Removable Volumes", device["detail"])
                self.assertNotIn("No bootloader", device["detail"])
        self.assertEqual(list(drive.path.glob("*.uf2")), [])

    def test_permission_error_is_explained(self):
        Drive(self.volumes)
        with mock.patch.object(flash_module.os, "open", side_effect=PermissionError(errno.EPERM, "no")):
            with self.assertRaisesRegex(FlashError, "Removable Volumes"):
                self.flasher().flash(uf2())


class ApiTest(Case):
    def setUp(self):
        super().setUp()
        self.firmware = StubFirmware(self.tmp)
        web = self.tmp / "web"
        web.mkdir()
        (web / "index.html").write_text("<p>hi</p>")
        (self.tmp / "secret.txt").write_text("secret")
        self.app = App(self.tmp / "data", self.firmware, self.flasher(), web)
        self.server = Server(("127.0.0.1", 0), self.app)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.firmware.gate.set)

    def request(self, method, path, body=None, headers=None, raw=False):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        send = {} if method == "GET" else {"Content-Type": "application/json"}
        send.update(headers or {})
        payload = body if isinstance(body, (bytes, type(None))) else json.dumps(body).encode()
        connection.request(method, path, payload, send)
        response = connection.getresponse()
        data = response.read()
        connection.close()
        return response.status, data if raw else json.loads(data)

    def build(self, name="v1"):
        status, build = self.request("POST", "/api/builds", {"name": name, "config": {"k": 1}})
        self.assertEqual(status, 202, build)
        return build["id"]

    def wait(self, build_id):
        for _ in range(500):
            _, build = self.request("GET", f"/api/builds/{build_id}")
            if build["status"] in ("succeeded", "failed"):
                return build
            time.sleep(0.01)
        self.fail("build did not finish")

    def test_draft_presets_and_validation(self):
        self.assertEqual(self.request("GET", "/api/config")[1], {"config": {"from": "current"}})
        self.assertEqual(self.request("PUT", "/api/config", {"config": {"a": 1}}), (200, {"ok": True}))
        status, error = self.request("PUT", "/api/config", {"config": {"bad": True}})
        self.assertEqual((status, error["details"]), (400, ["bad binding"]))
        self.assertEqual(self.request("GET", "/api/config")[1], {"config": {"a": 1}})
        self.assertEqual([p["id"] for p in self.request("GET", "/api/presets")[1]], ["current", "miryoku"])
        self.assertEqual(self.request("GET", "/api/catalog")[1], {"groups": [], "mods": []})
        self.assertTrue(self.request("GET", "/api/status")[1]["builder"]["ready"])

    def test_build_rename_restore_download_delete(self):
        build_id = self.build("v1")
        build = self.wait(build_id)
        self.assertEqual((build["status"], build["config"]), ("succeeded", {"k": 1}))
        self.assertIn("building v1", build["log"])
        status, renamed = self.request("PATCH", f"/api/builds/{build_id}", {"name": "daily driver"})
        self.assertEqual((renamed["name"], renamed["firmwareName"]), ("daily driver", "v1"))
        self.assertEqual(self.request("PATCH", f"/api/builds/{build_id}", {"name": 'x"; };'})[0], 400)
        self.assertEqual(self.request("POST", f"/api/builds/{build_id}/restore")[1], {"config": {"k": 1}})
        self.assertEqual(self.request("GET", "/api/config")[1], {"config": {"k": 1}})
        status, data = self.request("GET", f"/api/builds/{build_id}/files/left.uf2", raw=True)
        self.assertEqual((status, data), (200, self.firmware.images["left"]))
        second = self.build("v2")
        self.wait(second)
        self.assertEqual([b["id"] for b in self.request("GET", "/api/builds")[1]], [second, build_id, "stock"])
        self.assertEqual(self.request("DELETE", f"/api/builds/{build_id}"), (200, {"ok": True}))
        self.assertEqual(self.request("GET", f"/api/builds/{build_id}")[0], 404)
        self.assertEqual(self.request("DELETE", "/api/builds/stock")[0], 409)
        self.assertEqual(self.request("PATCH", "/api/builds/stock", {"name": "x"})[0], 409)

    def test_one_build_at_a_time(self):
        self.firmware.gate.clear()
        build_id = self.build()
        self.assertEqual(self.request("POST", "/api/builds", {"name": "b", "config": {}})[0], 409)
        self.assertEqual(self.request("DELETE", f"/api/builds/{build_id}")[0], 409)
        self.assertEqual(self.request("POST", f"/api/builds/{build_id}/flash", {"side": "left"})[0], 409)
        self.firmware.gate.set()
        self.wait(build_id)
        self.wait(self.build("again"))

    def test_builder_not_ready_and_bad_input(self):
        self.firmware.ready = False
        status, error = self.request("POST", "/api/builds", {"name": "v", "config": {}})
        self.assertEqual((status, error["error"]), (503, "Docker is not running."))
        for name in ("", "   ", "x" * 33, "a/b", "a\nb", None):
            self.assertEqual(self.request("POST", "/api/builds", {"name": name, "config": {}})[0], 400, name)
        self.assertEqual(len(self.request("GET", "/api/builds")[1]), 1)

    def test_failed_or_partial_build_cannot_be_flashed(self):
        drive = Drive(self.volumes)
        self.firmware.fail = True
        build_id = self.build()
        build = self.wait(build_id)
        self.assertEqual((build["status"], build["error"]), ("failed", "compile error"))
        for side in ("left", "right"):
            self.assertEqual(self.request("POST", f"/api/builds/{build_id}/flash", {"side": side})[0], 409)
        self.assertEqual(self.request("GET", f"/api/builds/{build_id}/files/left.uf2")[0], 409)
        self.assertEqual(list(drive.path.glob("*.uf2")), [])

    def test_swapped_or_invalid_images_fail_the_build(self):
        good = dict(self.firmware.images)
        for images in ({"left": good["right"], "right": good["left"]},
                       {"left": good["left"][:-512], "right": good["right"]}):
            self.firmware.images = images
            self.assertEqual(self.wait(self.build())["status"], "failed")  # same name reused after failure

    def test_flash_correct_side_and_history(self):
        build_id = self.build("v1")
        self.wait(build_id)
        for side in ("right", "left"):
            drive = Drive(self.volumes)
            self.app.flasher = self.flasher(drive)
            self.assertTrue(self.request("GET", "/api/device")[1]["connected"])
            status, result = self.request("POST", f"/api/builds/{build_id}/flash", {"side": side})
            self.assertEqual(status, 200, result)
            self.assertEqual(drive.received, self.firmware.images[side])
        self.request("PATCH", f"/api/builds/{build_id}", {"name": "renamed"})
        _, status_body = self.request("GET", "/api/status")
        left = status_body["lastFlashed"]["left"]
        self.assertEqual((left["name"], left["firmwareName"]), ("renamed", "v1"))
        _, build = self.request("GET", f"/api/builds/{build_id}")
        self.assertTrue(build["flashed"]["left"] and build["flashed"]["right"])

    def test_flash_stock(self):
        drive = Drive(self.volumes)
        self.app.flasher = self.flasher(drive)
        status, result = self.request("POST", "/api/builds/stock/flash", {"side": "right"})
        self.assertEqual(status, 200, result)
        self.assertEqual(drive.received, (REAL_STOCK / "right.uf2").read_bytes())
        self.assertEqual(result["lastFlashed"]["right"]["buildId"], "stock")

    def test_tampered_or_swapped_file_is_not_flashed(self):
        drive = Drive(self.volumes)
        stock = self.firmware.stock_dir
        shutil.copy(stock / "right.uf2", stock / "left.uf2")
        self.assertEqual(self.request("POST", "/api/builds/stock/flash", {"side": "left"})[0], 409)
        build_id = self.build()
        self.wait(build_id)
        directory = self.app.store.build_dir(build_id)
        shutil.copy(directory / "right.uf2", directory / "left.uf2")
        self.assertEqual(self.request("POST", f"/api/builds/{build_id}/flash", {"side": "left"})[0], 409)
        self.assertEqual(self.request("POST", f"/api/builds/{build_id}/flash", {"side": "middle"})[0], 400)
        self.assertEqual(list(drive.path.glob("*.uf2")), [])

    def test_failed_flash_is_not_recorded(self):
        status, error = self.request("POST", "/api/builds/stock/flash", {"side": "left"})
        self.assertEqual(status, 409)
        self.assertIn("No bootloader", error["error"])
        self.assertIsNone(self.request("GET", "/api/status")[1]["lastFlashed"]["left"])

    def test_duplicate_names_are_refused(self):
        first = self.build("Daily")
        self.wait(first)
        self.request("PATCH", f"/api/builds/{first}", {"name": "Work"})
        for name in ("daily", " WORK ", "original firmware"):
            status, error = self.request("POST", "/api/builds", {"name": name, "config": {}})
            self.assertEqual(status, 409, name)
            self.assertIn("already called", error["error"])
        # A build may keep its own names.
        for name in ("WORK", "daily"):
            self.assertEqual(self.request("PATCH", f"/api/builds/{first}", {"name": name})[0], 200, name)
        self.firmware.fail = True
        failed = self.build("retry")
        self.wait(failed)
        self.firmware.fail = False
        second = self.build("Retry")
        self.wait(second)
        self.assertEqual(self.request("PATCH", f"/api/builds/{second}", {"name": "DAILY"})[0], 409)
        self.assertEqual(self.request("PATCH", f"/api/builds/{failed}", {"name": "daily"})[0], 409)

    def test_partial_flash_marks_the_half_unknown(self):
        build_id = self.build("v1")
        self.wait(build_id)
        flash = lambda: self.request("POST", f"/api/builds/{build_id}/flash", {"side": "left"})
        last = lambda: self.request("GET", "/api/status")[1]["lastFlashed"]
        self.app.flasher = self.flasher(Drive(self.volumes))
        self.assertEqual(flash()[0], 200)
        before = last()["left"]
        self.assertEqual((before["name"], before["firmwareName"]), ("v1", "v1"))

        # Fails before anything is written: the old record stays.
        self.assertEqual(flash()[0], 409)  # no drive
        self.assertEqual(last()["left"], before)
        Drive(self.volumes, "stays")
        with mock.patch.object(flash_module.os, "open", side_effect=PermissionError(errno.EPERM, "no")):
            self.app.flasher = self.flasher()
            self.assertEqual(flash()[0], 409)
        self.assertEqual(last()["left"], before)

        # The drive takes the file but never restarts: contents unknown.
        self.assertEqual(flash()[0], 409)
        after = last()["left"]
        self.assertEqual({k: after[k] for k in ("unknown", "buildId", "name", "firmwareName")},
                         {"unknown": True, "buildId": None, "name": None, "firmwareName": None})
        self.assertGreater(after["at"], before["at"])
        self.assertIsNone(last()["right"])

    def test_web_safety(self):
        self.assertEqual(self.request("GET", "/", raw=True), (200, b"<p>hi</p>"))
        for path in ("/../secret.txt", "/%2e%2e/secret.txt", "/..%2fsecret.txt", "//etc/passwd", "/.hidden"):
            self.assertEqual(self.request("GET", path)[0], 404, path)
        self.assertEqual(self.request("GET", "/api/builds/..%2f..")[0], 404)
        self.assertEqual(self.request("GET", "/api/status", headers={"Host": "evil.example"})[0], 403)
        self.assertEqual(self.request("PUT", "/api/config", b"{}", {"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.request("PUT", "/api/config", {"config": {}},
                                      {"Origin": "http://evil.example"})[0], 403)
        self.assertEqual(self.request("PUT", "/api/config", None, {"Content-Length": "9999999"})[0], 413)
        self.assertEqual(self.request("PUT", "/api/config", b"[" * 100000)[0], 400)
        self.assertEqual(self.request("PUT", "/api/config", b"[1]")[0], 400)
        self.assertEqual(self.request("PUT", "/api/status", {})[0], 405)
        self.assertEqual(self.request("GET", "/api/nothing")[0], 404)


class RecoveryTest(Case):
    def test_interrupted_build_is_failed_and_corrupt_draft_set_aside(self):
        store = Store(self.tmp / "data", self.tmp / "nostock")
        meta = store.create("v", {})
        store.recover()
        self.assertEqual(store.meta(meta["id"])["status"], "failed")
        self.assertEqual(store.list()[-1]["status"], "failed")  # stock files missing
        (self.tmp / "data" / "draft.json").write_text("{nope")
        self.assertIsNone(store.load_draft())
        self.assertTrue((self.tmp / "data" / "draft.corrupt.json").exists())


if __name__ == "__main__":
    unittest.main()
