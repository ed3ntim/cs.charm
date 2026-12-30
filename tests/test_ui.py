# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# Copyright (c) 2026 ed3n
"""Every sidebar panel draws, with only existing properties, operators and icons."""

import unittest

import bpy

from cs_charm.library import registry
from cs_charm.ui import panels
from panel_probe import draw


class PanelTest(unittest.TestCase):
    def test_all_panels(self):
        registry.refresh(bpy.context)
        state = bpy.context.window_manager.cs_charm
        self.assertIn(("operator", "cs_charm.place_interactive"), draw(panels.CSCHARM_PT_placement))
        for i, item in enumerate(state.items):
            if item.has_missing:
                continue
            with self.subTest(item.name):    # the fixtures include a Sticker Slab
                state.index = i
                self.assertIn(("list", "CSCHARM_UL_library"), draw(panels.CSCHARM_PT_library))
                self.assertEqual(bpy.ops.cs_charm.spawn_at_cursor(), {"FINISHED"})
                shown = draw(panels.CSCHARM_PT_active)
                self.assertIn(("section", "cs_charm_physics"), shown)
                self.assertEqual(shown[-1], ("operator", "cs_charm.delete"))
                self.assertEqual(bpy.ops.cs_charm.delete(), {"FINISHED"})


if __name__ == "__main__":
    unittest.main()
