"""Run from totem-configurator/:  python3 -m unittest discover -s firmware/tests -t ."""

import copy
import json
import unittest
from pathlib import Path

from firmware import generator

FIRMWARE = Path(generator.__file__).parent


def preset(name):
    return json.loads((FIRMWARE / "presets" / (name + ".json")).read_text("utf-8"))


CURRENT = preset("current")["config"]


class PresetTests(unittest.TestCase):
    def test_presets_are_valid_and_labelled(self):
        catalog = json.loads((FIRMWARE / "catalog.json").read_text("utf-8"))
        known = {k["code"] for g in catalog["groups"] for k in g["keys"]}
        for name in ("current", "miryoku"):
            with self.subTest(name):
                data = preset(name)
                self.assertEqual(data["id"], name)
                self.assertEqual(generator.validate(data["config"]), [])
                generator.generate_keymap(data["config"], "v1")
                for layer in data["config"]["layers"]:
                    for binding in layer["bindings"]:
                        if "key" in binding:
                            self.assertIn(binding["key"], known)

    def test_current_matches_recovered_firmware_settings(self):
        self.assertEqual(CURRENT["profiles"]["homeRow"], {
            "flavor": "tap-preferred", "tappingTermMs": 170, "quickTapMs": 100,
            "requirePriorIdleMs": 100, "positional": False})
        self.assertEqual(CURRENT["profiles"]["thumb"]["tappingTermMs"], 200)
        self.assertEqual(CURRENT["combos"][0]["positions"], [0, 1])
        self.assertEqual(CURRENT["layers"][3]["bindings"][4], {"type": "version"})

    def test_miryoku_every_layer_reachable_from_both_hands(self):
        thumbs = preset("miryoku")["config"]["layers"][0]["bindings"][32:]
        for layer in (1, 2, 3):
            held_by = {"left" if i < 3 else "right"
                       for i, b in enumerate(thumbs) if b.get("layer") == layer}
            self.assertEqual(held_by, {"left", "right"}, layer)


class GeneratorTests(unittest.TestCase):
    def test_version_name_is_typed(self):
        text = generator.generate_keymap(CURRENT, "Ab 2._-")
        self.assertIn("&macro_tap &kp LS(A) &kp B &kp SPACE &kp N2 &kp DOT &kp UNDER &kp MINUS", text)

    def test_timing_override_creates_its_own_behavior(self):
        config = copy.deepcopy(CURRENT)
        config["layers"][0]["bindings"][10]["timing"] = {"tappingTermMs": 333}
        text = generator.generate_keymap(config, "v")
        self.assertEqual(text.count('compatible = "zmk,behavior-hold-tap"'), 3)
        self.assertIn("tapping-term-ms = <333>;", text)

    def test_zero_disables_optional_timings(self):
        config = copy.deepcopy(CURRENT)
        for profile in config["profiles"].values():
            profile.update(quickTapMs=0, requirePriorIdleMs=0)
        text = generator.generate_keymap(config, "v")
        self.assertNotIn("quick-tap-ms", text)
        self.assertNotIn("require-prior-idle-ms", text)

    def test_positional_triggers_are_the_other_hand_and_thumbs(self):
        text = generator.generate_keymap(preset("miryoku")["config"], "v")
        self.assertIn("hold-trigger-key-positions = <5 6 7 8 9 15 16 17 18 19 26 27 28 29 30 31 "
                      "32 33 34 35 36 37>;", text)
        self.assertIn("hold-trigger-key-positions = <0 1 2 3 4 10 11 12 13 14 20 21 22 23 24 25 "
                      "32 33 34 35 36 37>;", text)


class RuleTests(unittest.TestCase):
    RULE = [{"ifLayers": [1, 2], "thenLayer": 3}]

    def without_adj_keys(self):
        config = copy.deepcopy(CURRENT)
        for layer in config["layers"]:
            layer["bindings"] = [{"type": "trans"} if b.get("layer") == 3 else b
                                 for b in layer["bindings"]]
        config["conditionalLayers"] = self.RULE
        return config

    def test_conditional_target_without_switch_keys_is_allowed(self):
        self.assertEqual(generator.validate(self.without_adj_keys()), [])

    def test_conditional_target_cannot_also_be_switched_to(self):
        switches = ({"type": "mo", "layer": 3}, {"type": "lt", "layer": 3, "key": "A"},
                    {"type": "tog", "layer": 3}, {"type": "sl", "layer": 3})
        for switch in switches:
            for on_combo in (False, True):
                with self.subTest(switch=switch["type"], combo=on_combo):
                    config = self.without_adj_keys()
                    if on_combo:
                        config["combos"][0]["binding"] = switch
                    else:
                        config["layers"][0]["bindings"][0] = switch
                    errors = generator.validate(config)
                    self.assertEqual(len(errors), 1)
                    self.assertIn("Layer ADJ turns on automatically", errors[0])

    def combos(self, first, second, positions=(1, 0)):
        config = copy.deepcopy(CURRENT)
        config["combos"][0]["layers"] = first
        config["combos"].append(dict(config["combos"][0], positions=list(positions), layers=second))
        return generator.validate(config)

    def test_duplicate_combos_with_overlapping_layers_are_rejected(self):
        for first, second in (([], []), ([], [2]), ([1], []), ([0, 1], [1, 2])):
            with self.subTest(first=first, second=second):
                self.assertEqual(self.combos(first, second),
                                 ["Combo 2 uses the same keys as combo 1 on the same layer."])

    def test_distinct_combos_are_allowed(self):
        self.assertEqual(self.combos([0], [1]), [])
        self.assertEqual(self.combos([], [], positions=(0, 2)), [])

    def test_text_limit(self):
        config = copy.deepcopy(CURRENT)
        config["layers"][0]["bindings"][0] = {"type": "text", "text": "x" * 60}
        self.assertEqual(generator.validate(config), [])
        self.assertLessEqual(2 * 2 * generator.MAX_TEXT, generator.QUEUE_SIZE)


class InjectionTests(unittest.TestCase):
    PAYLOADS = (
        'A>; }; };\n/ { evil {', "A &bootloader", "A\n#include \"/etc/passwd\"", "LS(A", "LS(A))",
        "ZZ(A)", "EVIL", "", "a", "A ", "A\n", "/*", "$(id)", None, 5, ["A"],
    )

    def rejected(self, mutate):
        config = copy.deepcopy(CURRENT)
        mutate(config)
        self.assertTrue(generator.validate(config))
        with self.assertRaises(ValueError):
            generator.generate_keymap(config, "v")

    def test_keycodes(self):
        for payload in self.PAYLOADS:
            with self.subTest(payload=payload):
                self.rejected(lambda c: c["layers"][0]["bindings"].__setitem__(
                    0, {"type": "kp", "key": payload}))

    def test_other_strings(self):
        bad = 'x"; }; evil { a = "'
        edits = (
            lambda c: c["layers"][0].__setitem__("name", bad),
            lambda c: c["layers"][0].__setitem__("name", "BASE\n"),
            lambda c: c["layers"][0]["bindings"].__setitem__(0, {"type": bad}),
            lambda c: c["layers"][0]["bindings"].__setitem__(0, {"type": "sk", "mod": bad}),
            lambda c: c["layers"][0]["bindings"].__setitem__(0, {"type": "bt", "action": bad}),
            lambda c: c["layers"][0]["bindings"].__setitem__(0, {"type": "out", "action": bad}),
            lambda c: c["layers"][0]["bindings"].__setitem__(0, {"type": "mo", "layer": "1>; evil"}),
            lambda c: c["layers"][0]["bindings"].__setitem__(0, {"type": "text", "text": "a\nb"}),
            lambda c: c["layers"][0]["bindings"].__setitem__(0, {"type": "text", "text": "x" * 61}),
            lambda c: c["profiles"]["thumb"].__setitem__("flavor", bad),
            lambda c: c["profiles"]["thumb"].__setitem__("tappingTermMs", "200>; evil"),
            lambda c: c["profiles"]["thumb"].__setitem__("tappingTermMs", True),
            lambda c: c["layers"][0]["bindings"][10].__setitem__("timing", {bad: 1}),
            lambda c: c["combos"][0].__setitem__("positions", [0, "1>; evil"]),
            lambda c: c["combos"][0].__setitem__("timeoutMs", bad),
            lambda c: c.__setitem__("conditionalLayers", [{"ifLayers": [1, bad], "thenLayer": 3}]),
        )
        for number, edit in enumerate(edits):
            with self.subTest(number):
                self.rejected(edit)

    def test_typed_text_never_reaches_devicetree_verbatim(self):
        config = copy.deepcopy(CURRENT)
        config["layers"][0]["bindings"][0] = {"type": "text", "text": '>; }; evil {'}
        config["combos"][0]["name"] = '"; evil'
        self.assertNotIn("evil", generator.generate_keymap(config, "v"))

    def test_version_name(self):
        for name in ('a"b', "a\nb", "a\n", "", "x" * 33, "é", None):
            with self.subTest(name=name), self.assertRaises(ValueError):
                generator.generate_keymap(CURRENT, name)

    def test_malformed_shapes_return_errors_instead_of_crashing(self):
        for config in (None, [], {}, {"schema": 1, "layers": [None]},
                       {**CURRENT, "profiles": []}, {**CURRENT, "combos": [None]},
                       {**CURRENT, "conditionalLayers": [None]}):
            with self.subTest(config=str(config)[:60]):
                self.assertTrue(generator.validate(config))


if __name__ == "__main__":
    unittest.main()
