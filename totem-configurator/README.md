# TOTEM Configurator

A self-hosted web app for the wireless TOTEM (XIAO nRF52840, ZMK v0.3.0): edit the keymap
and hold-tap timing, build firmware, name versions and flash them.

## Setup (macOS)

You need Python 3.9+ and Docker Desktop. Start Docker Desktop, then:

```sh
./run.sh
```

Open <http://localhost:8737>. The first build downloads ZMK and its toolchain, which takes
several minutes. Later builds reuse the download.

## Use

1. Click a key on the drawing to change its binding or timing. Adjust the shared timing
   values on the left.
2. Name the version (1 to 32 characters: letters, digits, spaces, `.` `_` `-`) and build it.
   Each name must be new (capitals are ignored); the name of a failed build can be reused.
3. Flash it (below).

The starting keymap was decoded from your original firmware; a Miryoku-style thumb preset
is also available. Every build is kept with its settings, so you can restore it into the
editor, rename it, download its files or delete it.

**Which version is on the keyboard?** The app shows what it last flashed to each half. The
keyboard itself can also tell you: on the ADJ layer, the version key (top row, fifth key of
the left half in the presets) types the name the firmware was built with. Renaming a version
in the app does not change what the keyboard types. The original firmware has no such key.

## Flashing

1. Connect **one** half to this computer with a USB data cable.
2. Double-tap that half's reset button. A drive appears (for example `XIAO-SENSE`).
3. In the app, choose the version, say whether the **left** or **right** half is connected,
   and flash. The drive disappears and the half restarts.

The drive does not say which half it is, so check before you confirm. If you flash the wrong
side, double-tap reset again and flash the right file.

The first time, flash **both halves**, because the ZMK version differs from the original
firmware. After that, keymap and timing changes only need the **left** half.

The app reports success only if the whole file was written and the drive then restarted.
It refuses to flash unless exactly one XIAO nRF52840 bootloader drive is mounted, and if the
file is not a complete nRF52840 UF2 or differs from what was recorded for that half. If a
flash fails after writing has started, that half is shown as unknown until you flash it again.

On macOS, if reading or writing the drive is refused, allow your terminal under System Settings > Privacy &
Security > Files and Folders > Removable Volumes. macOS may also show a "disk not ejected
properly" notice after a flash; that is expected.

If the computer no longer reconnects over Bluetooth after an upgrade, remove TOTEM from the
computer's Bluetooth settings and pair it again.

**If the two halves no longer find each other**, clear their stored pairings. This is done by
hand, not from the app:

1. Put one half in bootloader mode and drag `firmware/recovery/settings_reset.uf2` onto the drive.
2. Do the same with the other half.
3. Flash your version's `left.uf2` and `right.uf2` again (from the app), then reset both halves
   at about the same time so they pair.
4. Remove TOTEM from your computer's Bluetooth settings and pair it again.

A half running the reset file types nothing until you flash real firmware back onto it.

## Going back to the original firmware

The version list always ends with **Original firmware** (the files in `firmware/stock/`, a
copy of the ones in the TOTEM hardware repo). Flash it to both halves. Without the app, copy
`firmware/stock/left.uf2` or `right.uf2` onto the bootloader drive by hand.

## Data

Drafts, versions, logs and flash history are in `data/`. Back up that folder to keep them.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `TOTEM_HOST` | `127.0.0.1` | Address to listen on |
| `TOTEM_PORT` | `8737` | Port |
| `TOTEM_ALLOWED_HOSTS` | (empty) | Extra host names or IPs accepted in the browser address |
| `TOTEM_DATA_DIR` | `./data` | Where state is kept |
| `TOTEM_BUILDER` | `docker` | `docker`, or `local` when already inside the ZMK image |
| `TOTEM_VOLUME_ROOTS` | `/Volumes` on macOS, `/media` and `/run/media` on Linux | Where to look for the bootloader drive |

## Moving it to a server

```sh
TOTEM_BIND=192.168.1.10 TOTEM_ALLOWED_HOSTS=192.168.1.10 docker compose up -d --build
```

To bring your history, copy the contents of `data/` into the `totem-data` volume, for
example with `docker compose cp data/. totem-configurator:/data`.

Limits:

- **There is no authentication and no HTTPS.** Anyone who can reach the port can change the
  keymap, build and flash. Keep it on `127.0.0.1` or a trusted network, never the internet;
  to share more widely, put it behind a reverse proxy or VPN that requires a login.
- **Flashing only works for a keyboard plugged into the server**, not into the computer
  running your browser. Otherwise download the `.uf2` file and drag it onto the drive on
  your own computer.
- To flash on a Linux server, uncomment the `/media` mount in `docker-compose.yml`. The
  server must also mount the bootloader drive automatically, which headless systems often
  do not. This setup has not been tested with a real keyboard.

## Tests

```sh
python3 -m unittest server.tests.test_server
python3 -m unittest discover -s firmware/tests -t .
```

The tests use a temporary folder as a stand-in drive and never touch a real one.
