"""Turn the configurator's JSON config into a ZMK v0.3.0 totem.keymap.

Nothing from the config is copied into devicetree unchecked: keycodes, modifiers and
actions are matched against allow-lists, numbers are range checked, layer names are
restricted to a safe character set, and typed text is converted to keycodes.
"""

import json
import re
from pathlib import Path

KEY_COUNT = 38
MAX_LAYERS = 16
MAX_COMBOS = 32
# Two behaviour-queue slots per character: a text key pressed twice must still fit QUEUE_SIZE.
MAX_TEXT = 60
QUEUE_SIZE = 256
MAX_VERSION = 32

FLAVORS = ("hold-preferred", "balanced", "tap-preferred", "tap-unless-interrupted")
MODS = ("LSHFT", "RSHFT", "LCTRL", "RCTRL", "LALT", "RALT", "LGUI", "RGUI")
MOD_FUNCTIONS = ("LS", "RS", "LC", "RC", "LA", "RA", "LG", "RG")
BT_ACTIONS = ("BT_CLR", "BT_CLR_ALL", "BT_NXT", "BT_PRV", "BT_SEL")
OUT_ACTIONS = ("OUT_TOG", "OUT_USB", "OUT_BLE")
TIMING_RANGES = {
    "tappingTermMs": (50, 1000),
    "quickTapMs": (0, 1000),
    "requirePriorIdleMs": (0, 1000),
}
TIMING_FIELDS = ("flavor", *TIMING_RANGES, "positional")
PROFILES = ("homeRow", "thumb")
DEFAULT_PROFILE = {"mt": "homeRow", "lt": "thumb"}

LEFT_KEYS = (0, 1, 2, 3, 4, 10, 11, 12, 13, 14, 20, 21, 22, 23, 24, 25)
RIGHT_KEYS = (5, 6, 7, 8, 9, 15, 16, 17, 18, 19, 26, 27, 28, 29, 30, 31)
THUMB_KEYS = (32, 33, 34, 35, 36, 37)
ROWS = (range(0, 10), range(10, 20), range(20, 32), range(32, 38))

_LAYER_NAME = re.compile(r"[A-Za-z0-9 ._+-]{1,16}\Z")
_VERSION_NAME = re.compile(r"[A-Za-z0-9 ._-]{1,%d}\Z" % MAX_VERSION)
_WRAPPED = re.compile(r"((?:(?:%s)\()*)([A-Z0-9_]+)(\)*)\Z" % "|".join(MOD_FUNCTIONS))


def _load_base_codes():
    catalog = json.loads((Path(__file__).parent / "catalog.json").read_text("utf-8"))
    return frozenset(
        key["code"]
        for group in catalog["groups"]
        for key in group["keys"]
        if "(" not in key["code"]
    ) | frozenset(MODS)


BASE_CODES = _load_base_codes()

# US layout: printable ASCII -> ZMK keycode expression.
_CHAR_CODES = {
    " ": "SPACE", "!": "EXCL", '"': "DQT", "#": "HASH", "$": "DLLR", "%": "PRCNT",
    "&": "AMPS", "'": "SQT", "(": "LPAR", ")": "RPAR", "*": "STAR", "+": "PLUS",
    ",": "COMMA", "-": "MINUS", ".": "DOT", "/": "FSLH", ":": "COLON", ";": "SEMI",
    "<": "LT", "=": "EQUAL", ">": "GT", "?": "QMARK", "@": "AT", "[": "LBKT",
    "\\": "BSLH", "]": "RBKT", "^": "CARET", "_": "UNDER", "`": "GRAVE", "{": "LBRC",
    "|": "PIPE", "}": "RBRC", "~": "TILDE",
}
_CHAR_CODES.update({str(d): "N%d" % d for d in range(10)})
for _letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
    _CHAR_CODES[_letter] = "LS(%s)" % _letter
    _CHAR_CODES[_letter.lower()] = _letter


def is_valid_key(key):
    if not isinstance(key, str) or len(key) > 64:
        return False
    match = _WRAPPED.match(key)
    if not match:
        return False
    prefix, base, closing = match.groups()
    return prefix.count("(") == len(closing) and base in BASE_CODES


def _is_int(value, low, high):
    return type(value) is int and low <= value <= high


def _check_timing(timing, where, errors, partial):
    if not isinstance(timing, dict):
        errors.append("%s: timing settings must be an object." % where)
        return
    for field in timing:
        if field not in TIMING_FIELDS:
            errors.append("%s: unknown timing setting %r." % (where, str(field)[:40]))
    if not partial:
        for field in TIMING_FIELDS:
            if field not in timing:
                errors.append("%s: %s is missing." % (where, field))
    if "flavor" in timing and timing["flavor"] not in FLAVORS:
        errors.append("%s: flavor must be one of %s." % (where, ", ".join(FLAVORS)))
    for field, (low, high) in TIMING_RANGES.items():
        if field in timing and not _is_int(timing[field], low, high):
            errors.append("%s: %s must be a whole number from %d to %d." % (where, field, low, high))
    if "positional" in timing and type(timing["positional"]) is not bool:
        errors.append("%s: positional must be true or false." % where)


def _check_binding(binding, where, layer_count, errors):
    if not isinstance(binding, dict):
        errors.append("%s: binding must be an object." % where)
        return
    kind = binding.get("type")
    if kind in ("trans", "none", "bootloader", "sys_reset", "caps_word", "version"):
        return
    if kind in ("kp", "mt", "lt") and not is_valid_key(binding.get("key")):
        errors.append("%s: unknown keycode %r." % (where, str(binding.get("key"))[:40]))
    if kind in ("mt", "sk") and binding.get("mod") not in MODS:
        errors.append("%s: modifier must be one of %s." % (where, ", ".join(MODS)))
    if kind in ("lt", "mo", "tog", "sl") and not _is_int(binding.get("layer"), 0, layer_count - 1):
        errors.append("%s: layer does not exist." % where)
    if kind in ("mt", "lt"):
        if binding.get("profile", DEFAULT_PROFILE[kind]) not in PROFILES:
            errors.append("%s: profile must be homeRow or thumb." % where)
        if binding.get("timing") is not None:
            _check_timing(binding["timing"], where, errors, partial=True)
    elif kind == "bt":
        if binding.get("action") not in BT_ACTIONS:
            errors.append("%s: unknown Bluetooth action." % where)
        elif binding["action"] == "BT_SEL" and not _is_int(binding.get("index"), 0, 4):
            errors.append("%s: Bluetooth profile must be 0 to 4." % where)
    elif kind == "out":
        if binding.get("action") not in OUT_ACTIONS:
            errors.append("%s: unknown output action." % where)
    elif kind == "text":
        text = binding.get("text")
        if (not isinstance(text, str) or not 1 <= len(text) <= MAX_TEXT
                or any(c not in _CHAR_CODES for c in text)):
            errors.append("%s: text must be 1 to %d plain keyboard characters." % (where, MAX_TEXT))
    elif kind not in ("kp", "mo", "tog", "sl", "sk"):
        errors.append("%s: unknown binding type %r." % (where, str(kind)[:40]))


def _layer_targets(layers, combos):
    """Layers that a mo, lt, tog or sl binding (on a key or a combo) points at."""
    bindings = [b for layer in layers if isinstance(layer, dict)
                and isinstance(layer.get("bindings"), list) for b in layer["bindings"]]
    if isinstance(combos, list):
        bindings += [c.get("binding") for c in combos if isinstance(c, dict)]
    return {b["layer"] for b in bindings
            if isinstance(b, dict) and b.get("type") in ("mo", "lt", "tog", "sl")
            and type(b.get("layer")) is int}


def validate(config):
    """Return user-readable problems with a config; an empty list means it is valid."""
    errors = []
    if not isinstance(config, dict):
        return ["The configuration must be an object."]
    if config.get("schema") != 1 or type(config.get("schema")) is not int:
        errors.append("Unsupported configuration version (schema must be 1).")

    layers = config.get("layers")
    if not isinstance(layers, list) or not 1 <= len(layers) <= MAX_LAYERS:
        return errors + ["There must be between 1 and %d layers." % MAX_LAYERS]
    count = len(layers)
    for index, layer in enumerate(layers):
        if not isinstance(layer, dict):
            errors.append("Layer %d must be an object." % index)
            continue
        name = layer.get("name")
        if not isinstance(name, str) or not _LAYER_NAME.match(name):
            errors.append("Layer %d: name must be 1 to 16 letters, numbers, spaces or . _ + -" % index)
            name = str(index)
        bindings = layer.get("bindings")
        if not isinstance(bindings, list) or len(bindings) != KEY_COUNT:
            errors.append("Layer %s must have exactly %d keys." % (name, KEY_COUNT))
            continue
        for position, binding in enumerate(bindings):
            _check_binding(binding, "Layer %s, key %d" % (name, position), count, errors)

    profiles = config.get("profiles")
    if not isinstance(profiles, dict):
        errors.append("Timing profiles are missing.")
    else:
        for name in PROFILES:
            if name not in profiles:
                errors.append("Timing profile %s is missing." % name)
            else:
                _check_timing(profiles[name], "Profile %s" % name, errors, partial=False)

    conditionals = config.get("conditionalLayers", [])
    if not isinstance(conditionals, list) or len(conditionals) > MAX_LAYERS:
        errors.append("conditionalLayers must be a short list.")
    else:
        targets = _layer_targets(layers, config.get("combos", []))
        for item in conditionals:
            sources = item.get("ifLayers") if isinstance(item, dict) else None
            if (not isinstance(sources, list) or len(sources) < 2
                    or not all(_is_int(v, 0, count - 1) for v in sources)
                    or len(set(sources)) != len(sources)
                    or not _is_int(item.get("thenLayer"), 0, count - 1)
                    or item.get("thenLayer") in sources):
                errors.append("Conditional layers need two or more existing layers and a different target layer.")
            elif item["thenLayer"] in targets:
                target = layers[item["thenLayer"]]
                name = target.get("name") if isinstance(target, dict) else None
                errors.append(
                    "Layer %s turns on automatically from a conditional layer rule, so keys and "
                    "combos that switch to it would not work. Remove those keys or remove the rule."
                    % (name if isinstance(name, str) else item["thenLayer"]))

    combos = config.get("combos", [])
    if not isinstance(combos, list) or len(combos) > MAX_COMBOS:
        errors.append("There can be at most %d combos." % MAX_COMBOS)
    else:
        seen = []  # (positions, layer scope, combo number)
        for index, combo in enumerate(combos):
            where = "Combo %d" % (index + 1)
            if not isinstance(combo, dict):
                errors.append("%s must be an object." % where)
                continue
            positions = combo.get("positions")
            if (not isinstance(positions, list) or not 2 <= len(positions) <= 4
                    or not all(_is_int(v, 0, KEY_COUNT - 1) for v in positions)
                    or len(set(positions)) != len(positions)):
                errors.append("%s needs 2 to 4 different keys." % where)
            if not _is_int(combo.get("timeoutMs"), 1, 1000):
                errors.append("%s: timeout must be 1 to 1000 ms." % where)
            only = combo.get("layers", [])
            if not isinstance(only, list) or not all(_is_int(v, 0, count - 1) for v in only):
                errors.append("%s refers to a layer that does not exist." % where)
            elif (isinstance(positions, list) and all(type(v) is int for v in positions)):
                keys = frozenset(positions)
                scope = frozenset(only) or frozenset(range(count))
                for other_keys, other_scope, other in seen:
                    if keys == other_keys and scope & other_scope:
                        errors.append("%s uses the same keys as combo %d on the same layer." % (where, other))
                        break
                seen.append((keys, scope, index + 1))
            _check_binding(combo.get("binding"), where, count, errors)
    return errors


class _Behaviors:
    """Collects the custom hold-taps and macros that the bindings need."""

    def __init__(self, config, version_name):
        self.profiles = config["profiles"]
        self.version_name = version_name
        self.hold_taps = {}  # key -> label
        self.macros = {}  # text -> label
        self.uses_version = False

    def hold_tap(self, binding, position):
        kind = binding["type"]
        timing = dict(self.profiles[binding.get("profile", DEFAULT_PROFILE[kind])])
        timing.update(binding.get("timing") or {})
        hand = None
        if timing["positional"]:
            hand = "right" if position in RIGHT_KEYS or position >= 35 else "left"
        key = (kind, hand) + tuple(timing[f] for f in TIMING_FIELDS)
        if key not in self.hold_taps:
            self.hold_taps[key] = "ht_%s%d" % (kind, len(self.hold_taps))
        return self.hold_taps[key]

    def binding(self, b, position):
        kind = b["type"]
        if kind == "kp":
            return "&kp %s" % b["key"]
        if kind == "mt":
            return "&%s %s %s" % (self.hold_tap(b, position), b["mod"], b["key"])
        if kind == "lt":
            return "&%s %d %s" % (self.hold_tap(b, position), b["layer"], b["key"])
        if kind in ("mo", "tog", "sl"):
            return "&%s %d" % (kind, b["layer"])
        if kind == "sk":
            return "&sk %s" % b["mod"]
        if kind == "bt":
            if b["action"] == "BT_SEL":
                return "&bt BT_SEL %d" % b["index"]
            return "&bt %s" % b["action"]
        if kind == "out":
            return "&out %s" % b["action"]
        if kind == "text":
            if b["text"] not in self.macros:
                self.macros[b["text"]] = "txt%d" % len(self.macros)
            return "&%s" % self.macros[b["text"]]
        if kind == "version":
            self.uses_version = True
            return "&fw_version"
        return {"trans": "&trans", "none": "&none", "bootloader": "&bootloader",
                "sys_reset": "&sys_reset", "caps_word": "&caps_word"}[kind]


def _node(name, lines, indent):
    pad = "    " * indent
    return ["%s%s {" % (pad, name)] + ["%s    %s" % (pad, line) for line in lines] + ["%s};" % pad]


def _hold_tap_node(key, label):
    kind, hand, flavor, term, quick, idle, positional = key
    lines = [
        'compatible = "zmk,behavior-hold-tap";',
        "#binding-cells = <2>;",
        'flavor = "%s";' % flavor,
        "tapping-term-ms = <%d>;" % term,
    ]
    if quick:
        lines.append("quick-tap-ms = <%d>;" % quick)
    if idle:
        lines.append("require-prior-idle-ms = <%d>;" % idle)
    if positional:
        triggers = (RIGHT_KEYS if hand == "left" else LEFT_KEYS) + THUMB_KEYS
        lines.append("hold-trigger-key-positions = <%s>;" % " ".join(map(str, triggers)))
        lines.append("hold-trigger-on-release;")
    lines.append("bindings = <%s>, <&kp>;" % ("&kp" if kind == "mt" else "&mo"))
    return _node("%s: %s" % (label, label), lines, 2)


def _macro_node(label, text):
    taps = " ".join("&kp %s" % _CHAR_CODES[c] for c in text)
    return _node("%s: %s" % (label, label), [
        'compatible = "zmk,behavior-macro";',
        "#binding-cells = <0>;",
        "bindings = <&macro_tap %s>;" % taps,
    ], 2)


def generate_keymap(config, version_name):
    """Return the text of totem.keymap. Raises ValueError for invalid input."""
    errors = validate(config)
    if not isinstance(version_name, str) or not _VERSION_NAME.match(version_name):
        errors.append("Version name must be 1 to %d letters, numbers, spaces, dots, "
                      "underscores or hyphens." % MAX_VERSION)
    if errors:
        raise ValueError("; ".join(errors))

    behaviors = _Behaviors(config, version_name)

    layer_lines = []
    for index, layer in enumerate(config["layers"]):
        cells = [behaviors.binding(b, i) for i, b in enumerate(layer["bindings"])]
        rows = ["    " + "  ".join(cells[i] for i in row) for row in ROWS]
        layer_lines += _node("layer_%d" % index,
                             ['display-name = "%s";' % layer["name"], "bindings = <"] + rows + [">;"], 2)

    combo_lines = []
    for index, combo in enumerate(config.get("combos", [])):
        lines = [
            "timeout-ms = <%d>;" % combo["timeoutMs"],
            "key-positions = <%s>;" % " ".join(map(str, combo["positions"])),
            "bindings = <%s>;" % behaviors.binding(combo["binding"], combo["positions"][0]),
        ]
        if combo.get("layers"):
            lines.append("layers = <%s>;" % " ".join(map(str, combo["layers"])))
        combo_lines += _node("combo_%d" % index, lines, 2)

    conditional_lines = []
    for index, item in enumerate(config.get("conditionalLayers", [])):
        conditional_lines += _node("conditional_%d" % index, [
            "if-layers = <%s>;" % " ".join(map(str, item["ifLayers"])),
            "then-layer = <%d>;" % item["thenLayer"],
        ], 2)

    out = [
        "// Generated by the TOTEM configurator. Edits here are overwritten.",
        "// Version: %s" % version_name,
        "",
        "#include <behaviors.dtsi>",
        "#include <dt-bindings/zmk/keys.h>",
        "#include <dt-bindings/zmk/bt.h>",
        "#include <dt-bindings/zmk/outputs.h>",
        "",
        "/ {",
    ]
    if behaviors.hold_taps:
        out.append("    behaviors {")
        for key, label in behaviors.hold_taps.items():
            out += _hold_tap_node(key, label)
        out.append("    };")
    macro_lines = []
    for text, label in behaviors.macros.items():
        macro_lines += _macro_node(label, text)
    if behaviors.uses_version:
        macro_lines += _macro_node("fw_version", version_name)
    if macro_lines:
        out += ["    macros {"] + macro_lines + ["    };"]
    if combo_lines:
        out += ["    combos {", '        compatible = "zmk,combos";'] + combo_lines + ["    };"]
    if conditional_lines:
        out += ["    conditional_layers {", '        compatible = "zmk,conditional-layers";']
        out += conditional_lines + ["    };"]
    out += ["    keymap {", '        compatible = "zmk,keymap";'] + layer_lines + ["    };", "};", ""]
    return "\n".join(out)
