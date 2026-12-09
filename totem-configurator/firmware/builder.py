"""Build both TOTEM halves with ZMK v0.3.0.

TOTEM_BUILDER=docker (default) runs the ZMK build image with `docker run`.
TOTEM_BUILDER=local assumes this process already runs inside that image.

The west workspace (ZMK, Zephyr and modules) is downloaded once and kept in a named
Docker volume (docker mode) or in TOTEM_WORKSPACE (local mode); later builds need no
network.
"""

import os
import shutil
import struct
import subprocess
import threading
import uuid
from collections import deque
from pathlib import Path

from . import generator

HERE = Path(__file__).resolve().parent
ZMK_VERSION = "v0.3.0"
IMAGE = os.environ.get("TOTEM_BUILD_IMAGE", "zmkfirmware/zmk-build-arm:3.5")
VOLUME = os.environ.get("TOTEM_WORKSPACE_VOLUME", "totem-zmk-" + ZMK_VERSION)
BOARD = "seeeduino_xiao_ble"
TIMEOUT_SECONDS = int(os.environ.get("TOTEM_BUILD_TIMEOUT", "2700"))
UF2_FAMILY_NRF52840 = 0xADA52840

_SCRIPT = r"""#!/bin/bash
set -eo pipefail
MARKER="$WS/.totem-ready-%(version)s"
if [ ! -f "$MARKER" ]; then
    echo "First build: downloading ZMK %(version)s and Zephyr (several minutes, only once)."
    mkdir -p "$WS/config"
    cp "$JOB/west.yml" "$WS/config/west.yml"
    cd "$WS"
    [ -f .west/config ] || west init -l config
    west update --fetch-opt=--filter=tree:0
    touch "$MARKER"
fi
cd "$WS"
west zephyr-export >/dev/null
BUILD="$(mktemp -d)"
trap 'rm -rf "$BUILD"' EXIT
mkdir -p "$JOB/out"
for side in left right; do
    echo "Building the $side half..."
    west build -s zmk/app -d "$BUILD/$side" -b %(board)s -- \
        -DSHIELD="totem_$side" -DZMK_CONFIG="$JOB/config"
    cp "$BUILD/$side/zephyr/zmk.uf2" "$JOB/out/$side.uf2"
    cp "$BUILD/$side/zephyr/zephyr.dts" "$JOB/out/$side.dts"
done
""" % {"version": ZMK_VERSION, "board": BOARD}


class BuildError(Exception):
    pass


def _mode():
    mode = os.environ.get("TOTEM_BUILDER", "docker").strip().lower()
    return mode if mode in ("docker", "local") else "docker"


def _local_workspace():
    return Path(os.environ.get("TOTEM_WORKSPACE", "/workspace/totem-zmk"))


def _quiet(args):
    try:
        return subprocess.run(args, capture_output=True, timeout=15).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def builder_status():
    mode = _mode()
    if mode == "local":
        if not shutil.which("west"):
            return {"ready": False, "mode": mode,
                    "detail": "The ZMK build tools (west) are not installed in this environment."}
        detail = "Ready to build."
        if not (_local_workspace() / (".totem-ready-" + ZMK_VERSION)).exists():
            detail = "Ready. The first build also downloads ZMK and takes several minutes."
        return {"ready": True, "mode": mode, "detail": detail}

    if not shutil.which("docker"):
        return {"ready": False, "mode": mode,
                "detail": "Docker is not installed. Install Docker Desktop to build firmware."}
    if not _quiet(["docker", "info"]):
        return {"ready": False, "mode": mode,
                "detail": "Docker is not running. Start Docker Desktop, then try again."}
    first_time = not (_quiet(["docker", "image", "inspect", IMAGE])
                      and _quiet(["docker", "volume", "inspect", VOLUME]))
    detail = ("Ready. The first build also downloads the ZMK toolchain and takes several minutes."
              if first_time else "Ready to build.")
    return {"ready": True, "mode": mode, "detail": detail}


def _stop_leftover_builds():
    """A server stopped mid-build leaves its container running on the shared workspace."""
    try:
        found = subprocess.run(["docker", "ps", "-q", "--filter", "label=totem-workspace=" + VOLUME],
                               capture_output=True, text=True, timeout=15).stdout.split()
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise BuildError("Could not ask Docker about earlier builds: %s" % exc) from exc
    if found and not _quiet(["docker", "rm", "-f"] + found):
        raise BuildError("An earlier build is still running and could not be stopped.")


def _prepare_job(job, keymap):
    config = job / "config"
    shutil.copytree(HERE / "boards", config / "boards", ignore=shutil.ignore_patterns("*.txt"))
    (config / "totem.keymap").write_text(keymap, "utf-8")
    (config / "totem.conf").write_text(
        "CONFIG_ZMK_BEHAVIORS_QUEUE_SIZE=%d\n" % generator.QUEUE_SIZE, "utf-8")
    shutil.copy(HERE / "west.yml", job / "west.yml")
    (job / "build.sh").write_text(_SCRIPT, "utf-8")


def _run(command, env, log, on_timeout):
    tail = deque(maxlen=40)
    try:
        process = subprocess.Popen(command, env=env, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                   text=True, errors="replace", start_new_session=True)
    except OSError as exc:
        raise BuildError("Could not start the build: %s" % exc) from exc
    timed_out = threading.Event()

    def expire():
        timed_out.set()
        on_timeout()
        process.kill()

    timer = threading.Timer(TIMEOUT_SECONDS, expire)
    timer.daemon = True
    timer.start()
    try:
        for line in process.stdout:
            line = line.rstrip("\n")
            tail.append(line)
            log(line)
        code = process.wait()
    except BaseException:
        on_timeout()
        process.kill()
        raise
    finally:
        timer.cancel()
    if timed_out.is_set():
        raise BuildError("The build took longer than %d minutes and was stopped."
                         % (TIMEOUT_SECONDS // 60))
    if code != 0:
        errors = [line for line in tail if "error" in line.lower()]
        hint = errors[0].strip()[:300] if errors else "See the build log for details."
        raise BuildError("The firmware build failed (exit code %d). %s" % (code, hint))


def _check_uf2(path):
    try:
        header = path.read_bytes()[:32]
        magic0, magic1, flags = struct.unpack_from("<III", header, 0)
        family = struct.unpack_from("<I", header, 28)[0]
    except (OSError, struct.error) as exc:
        raise BuildError("The build did not produce %s." % path.name) from exc
    if magic0 != 0x0A324655 or magic1 != 0x9E5D5157 or not flags & 0x2000 or family != UF2_FAMILY_NRF52840:
        raise BuildError("%s is not an nRF52840 UF2 file." % path.name)


def build(config, version_name, out_dir, log):
    """Build both halves into out_dir and return {"left": Path, "right": Path}."""
    try:
        keymap = generator.generate_keymap(config, version_name)
    except ValueError as exc:
        raise BuildError(str(exc)) from exc

    status = builder_status()
    if not status["ready"]:
        raise BuildError(status["detail"])

    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    job = out_dir / (".job-" + uuid.uuid4().hex[:8])
    try:
        _prepare_job(job, keymap)
        (out_dir / "totem.keymap").write_text(keymap, "utf-8")
        env = dict(os.environ)
        if _mode() == "local":
            workspace = _local_workspace()
            workspace.mkdir(parents=True, exist_ok=True)
            env.update(WS=str(workspace), JOB=str(job))
            _run(["bash", str(job / "build.sh")], env, log, lambda: None)
        else:
            name = "totem-build-" + job.name[5:]
            _stop_leftover_builds()
            command = ["docker", "run", "--rm", "--name", name,
                       "--label", "totem-workspace=" + VOLUME,
                       "-v", "%s:/workspace" % VOLUME, "-v", "%s:/job" % job,
                       "-e", "WS=/workspace", "-e", "JOB=/job",
                       IMAGE, "bash", "/job/build.sh"]
            _run(command, env, log, lambda: _quiet(["docker", "kill", name]))
        results = {}
        for side in ("left", "right"):
            target = out_dir / (side + ".uf2")
            built = job / "out" / (side + ".uf2")
            _check_uf2(built)
            shutil.copy(built, target)
            shutil.copy(job / "out" / (side + ".dts"), out_dir / (side + ".dts"))
            results[side] = target
        return results
    finally:
        shutil.rmtree(job, ignore_errors=True)
