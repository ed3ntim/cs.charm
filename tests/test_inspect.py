# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# Copyright (c) 2026 ed3n
"""Inspect links: charm with pattern, Sticker Slab, wrong item, not in the library."""

import unittest

import bpy

from cs_charm.kit import inspect_link
from cs_charm.nodes import slab
from cs_charm.ui import panels
from panel_probe import draw
from test_slab import SlabTestCase

PREFIX = "steam://rungame/730/76561202255233023/+csgo_econ_action_preview%20"
DISCO_MAC = (PREFIX + "7F6FB2A2BC87B37E67B4755F7F577B4F7B17FCFFFFFF730F68DD7E77777F6F662FC8897CD69C5CB5")


def link(defindex, **keychain):
    return inspect_link.link(defindex=defindex, paintindex=0, keychains=[keychain] if keychain else [])


class InspectLinkTest(SlabTestCase):
    def setUp(self):
        super().setUp()
        self.flask.def_index, self.slab_charm.def_index = 25, 37    # setUp reloads the catalog

    def spawn_link(self, text):
        self.assertEqual(bpy.ops.cs_charm.import_inspect(link=text), {"FINISHED"})
        return bpy.context.active_object

    def test_charm_with_pattern(self):
        self.settings.random_pattern = True
        self.addCleanup(setattr, self.settings, "random_pattern", False)
        obj = self.spawn_link(DISCO_MAC)
        self.assertEqual((obj.cs_charm.charm_id, obj.cs_charm.pattern), (self.flask.id, 64311))

    def test_slab(self):
        self.state.sticker_id = "demo_star"
        for defindex in (1355, 4000):
            obj = self.spawn_link(link(defindex, id=37, sticker=2027))
            self.assertEqual(slab.sticker_of(obj).id, "demo_star_holo")
        obj = self.spawn_link(link(4000, id=37, sticker=99))    # sticker not in the library: empty slab
        self.assertIsNone(slab.sticker_of(obj))
        self.assertEqual(self.state.sticker_id, "demo_star")    # the pick of the user stays

    def test_errors(self):
        for text, message in ((inspect_link.link(defindex=7, paintindex=44), "cs.weapon"),
                              (link(1355, id=9), "Charm 9 is not"), (link(1355), "Charm 0 is not"), ("hello", "")):
            with self.assertRaisesRegex(RuntimeError, message):
                bpy.ops.cs_charm.import_inspect(link=text)

    def test_panel_row(self):
        self.assertIn(("operator", "cs_charm.import_inspect"), draw(panels.CSCHARM_PT_library))


del SlabTestCase    # its own tests run in test_slab
