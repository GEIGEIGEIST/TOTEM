# TOTEM Configurator: shared contract

Self-hosted web app to edit the TOTEM (wireless, XIAO nRF52840, ZMK v0.3.0) keymap and
hold-tap timing, build firmware, name versions and flash.

## Decisions (from the user)
- Runs on this Mac first; packaged with Docker Compose to move to a server later.
- Right side: BASE, NAVI, SYM shown together; ADJ in a separate tab. Left side: adjustable values.
- Click a key on the TOTEM drawing to assign its binding and timing values.
- Starts from the user's current firmware keymap; Miryoku-style thumb preset available.
- Version name: logged in app history AND built into firmware, typed by a key on ADJ.

## Layout and ownership (only edit what you own)
    totem-configurator/
      firmware/   (Firmware)  boards/shields/totem/, generator.py, builder.py, catalog.json,
                              presets/*.json, stock/{left,right}.uf2, tests/
      server/     (Backend)   app.py, store.py, flash.py, tests/
      web/        (Frontend)  index.html, app.js, styles.css, layout.js
      Dockerfile, docker-compose.yml, README.md, run.sh, .gitignore  (Backend)
      data/       runtime state, gitignored
Python 3 standard library only. No npm build step, no CDN dependencies.
This folder sits inside the TOTEM hardware repo; the app does not modify anything outside it.

## Key positions (0..37)
    0-4 | 5-9            top row
    10-14 | 15-19        home row
    20, 21-25 | 26-30, 31    bottom row; 20 and 31 are the outer pinky keys
    32-34 | 35-37        thumbs, left to right

## Config JSON
    {
      "schema": 1,
      "layers": [ {"id":"base","name":"BASE","bindings":[38 Binding]} , ... ],   // index = ZMK layer number
      "profiles": {
        "homeRow": Timing,      // default for "mt"
        "thumb":   Timing       // default for "lt"
      },
      "conditionalLayers": [ {"ifLayers":[1,2],"thenLayer":3} ],
      "combos": [ {"name":"esc","positions":[0,1],"timeoutMs":50,"binding":Binding,"layers":[]} ]
    }
    Timing = {"flavor":"hold-preferred|balanced|tap-preferred|tap-unless-interrupted",
              "tappingTermMs":int 50..1000, "quickTapMs":int 0..1000 (0=off),
              "requirePriorIdleMs":int 0..1000 (0=off),
              "positional":bool}   // true: hold only when the next key is on the other hand or a thumb
                                   // (hold-trigger-key-positions + hold-trigger-on-release)
    Binding is one of
      {"type":"kp","key":KEY}
      {"type":"mt","mod":MOD,"key":KEY,"profile":"homeRow|thumb","timing":Partial<Timing>?}
      {"type":"lt","layer":n,"key":KEY,"profile":"homeRow|thumb","timing":Partial<Timing>?}
      {"type":"mo"|"tog"|"sl","layer":n}
      {"type":"sk","mod":MOD}
      {"type":"trans"} {"type":"none"} {"type":"bootloader"} {"type":"sys_reset"} {"type":"caps_word"}
      {"type":"bt","action":"BT_CLR|BT_CLR_ALL|BT_NXT|BT_PRV|BT_SEL","index":0..4 (BT_SEL only)}
      {"type":"out","action":"OUT_TOG|OUT_USB|OUT_BLE"}
      {"type":"text","text":str}     // typed by a macro (the existing "@gif" macro)
      {"type":"version"}             // types the firmware version name
    KEY = ZMK keycode name, optionally wrapped in modifier functions, e.g. "A", "EXCL", "LS(RA(N4))".
    MOD = LSHFT RSHFT LCTRL RCTRL LALT RALT LGUI RGUI.
    All strings that reach devicetree MUST be validated against an allow-list (no injection).
    Version name: 1..32 chars of [A-Za-z0-9 ._-].

## Catalog (firmware/catalog.json)
    {"groups":[{"name":"Letters","keys":[{"code":"A","label":"A","name":"A"}]}, ...],
     "mods":[{"code":"LSHFT","label":"Shift"}, ...]}
    `label` is the short keycap text, `name` the searchable long name. Must include every KEY
    used by any preset, including wrapped forms such as "LS(RA(N4))".

## Presets (firmware/presets/<id>.json)
    {"id":"current","name":"...","description":"...","config":Config}
    Required: current.json (decoded from the user's firmware), miryoku.json.

## Python interface (Backend imports Firmware)
    # firmware/generator.py
    validate(config: dict) -> list[str]            # [] means valid; messages are user-readable
    generate_keymap(config: dict, version_name: str) -> str
    # firmware/builder.py
    class BuildError(Exception)
    builder_status() -> {"ready":bool,"mode":"docker"|"local","detail":str}
    build(config, version_name, out_dir: pathlib.Path, log: Callable[[str],None]) -> {"left":Path,"right":Path}
    Env: TOTEM_BUILDER=docker|local (docker: run the ZMK build image; local: already inside it).
    `firmware/` is importable as a package (has __init__.py).

## HTTP API (Backend serves, Frontend consumes). JSON; errors are {"error":str,"details":[str]?}
    GET  /                          static files from web/
    GET  /api/status                {"builder":{ready,mode,detail},"lastFlashed":{"left":Flash|null,"right":Flash|null}}
                                    Flash = {"buildId","name","firmwareName","at"}, or after a partial or failed write
                                    {"unknown":true,"buildId":null,"name":null,"firmwareName":null,"at"}
                                    Duplicate version names are refused (409). "text" is at most 60 characters.
                                    A conditional layer's thenLayer may not also be targeted by mo/lt/tog/sl.
    GET  /api/config                {"config":Config}                  // saved working draft
    PUT  /api/config  {config}      {"ok":true} | 400 with details     // body is {"config":Config}
    GET  /api/presets               [Preset]
    GET  /api/catalog               Catalog
    GET  /api/builds                [Build], newest first, always ends with the stock build
    GET  /api/builds/{id}           Build + {"log":str,"config":Config|null}
    POST /api/builds {"name","config"}   202 Build   (409 if a build is already running)
    PATCH /api/builds/{id} {"name"}      Build       (renames the app label only)
    DELETE /api/builds/{id}              {"ok":true} (not stock, not while building)
    POST /api/builds/{id}/restore        {"config":Config}  (also saves it as the draft)
    GET  /api/builds/{id}/files/{left|right}.uf2    download
    GET  /api/device                {"connected":bool,"volume":str|null,"detail":str}
    POST /api/builds/{id}/flash {"side":"left"|"right"}    {"ok":true,"lastFlashed":...} | 409
    Build = {"id","name","firmwareName","createdAt","status":"queued|building|succeeded|failed",
             "error":str|null,"stock":bool,"flashed":{"left":iso|null,"right":iso|null}}
    `name` is the editable label; `firmwareName` is what the keyboard types and never changes
    after the build. Stock build: id "stock", the original firmware in firmware/stock/.
    Mutating requests must send Content-Type: application/json.
    Default bind 127.0.0.1:8737 (TOTEM_HOST, TOTEM_PORT, TOTEM_ALLOWED_HOSTS).

## Facts the UI should reflect
- Flash: connect one half by USB, double-tap its reset button, a UF2 drive mounts, copy the file.
- The bootloader drive does not say which half it is: the user must confirm left/right.
- Keymap and timing live on the LEFT (central) half. Both halves need flashing the first time
  (the ZMK version changes from the stock firmware); afterwards keymap changes need only the left.
