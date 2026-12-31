# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# Copyright (c) 2026 ed3n
"""3D Viewport sidebar panels (tab "cs.charm"): Library, Placement, Active Charm."""

import bpy

from .. import utils
from ..kit import inspect_link, ui
from ..library import registry, sticker_registry
from ..library import shading as S
from ..nodes import material as M
from ..nodes import slab
from ..ops.spawn import charm_of
from .lists import RARITY_ICONS

TAB = "cs.charm"

# Inputs of the main groups shown in the Active Charm panel, by shader.
# Texture inputs are left out; every other input is drawn.
_TEXTURE_INPUTS = {
    "Color", "Normal Map", "Metal Pack", "Ambient Occlusion", "Tint Mask", "Detail",
    "Glitter Normal", "Glitter Mask", "Color Alpha", "Liquid Mask", "UV", "Shader", "Refract Mask",
}

_NODE_TITLES = {S.NODE_DETAIL_UV: "Detail Pattern", S.NODE_GLITTER_UV: "Glitter Flakes", S.NODE_GLASS: "Glass"}


def _sticker_info(layout, sticker):
    col = layout.column(align=True)
    col.label(text=sticker.label_text(), icon="IMAGE_RGB_ALPHA")
    from .lists import RARITY_ICONS
    col.label(text=f"{sticker.finish_label}, {sticker.rarity_label}",
              icon=RARITY_ICONS.get(sticker.rarity, "BLANK1"))


def draw_sticker_picker(layout, context):
    """Sticker picker under the library when the Sticker Slab is selected."""
    state = context.window_manager.cs_charm
    box = layout.box()
    box.label(text="Sticker for the Slab", icon="IMAGE_RGB_ALPHA")
    if not sticker_registry.is_loaded():
        # Panels may not write to the WindowManager: loading is an operator.
        box.operator("cs_charm.refresh_stickers", text="Load Stickers", icon="IMPORT")
        return
    lib = sticker_registry.get_library()
    box.prop(state, "sticker_search", text="", icon="VIEWZOOM")
    row = box.row(align=True)
    row.prop(state, "sticker_collection", text="")
    row = box.row(align=True)
    row.prop(state, "sticker_finish", text="")
    row.prop(state, "sticker_rarity", text="")
    box.template_list("CSCHARM_UL_stickers", "", state, "sticker_items", state, "sticker_index", rows=5)
    row = box.row()
    total, shown = sticker_registry.match_count(), len(state.sticker_items)
    text = f"{total} of {len(lib)} stickers"
    if shown < total:
        text += f" (first {shown})"
    row.label(text=text)
    row.operator("cs_charm.refresh_stickers", text="", icon="FILE_REFRESH")
    sticker = sticker_registry.selected_sticker(context)
    if sticker is None:
        box.label(text="Pick a sticker for new slabs", icon="INFO")
        return
    _sticker_info(box, sticker)
    icon_id = sticker_registry.preview_icon(sticker)
    if icon_id:
        box.template_icon(icon_value=icon_id, scale=6.0)
    if slab.is_slab(context.active_object):
        box.operator("cs_charm.set_sticker", icon="FILE_REFRESH")


class _Panel:
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = TAB


class CSCHARM_PT_library(_Panel, bpy.types.Panel):
    bl_label = "Library"
    bl_idname = "CSCHARM_PT_library"

    def draw(self, context):
        layout = self.layout
        state = context.window_manager.cs_charm
        catalog = registry.get_catalog()
        inspect_link.draw(layout, state, "cs_charm.import_inspect")
        ui.search(layout, state, "cs_charm.refresh_library")
        if not catalog.charms:
            ui.empty(layout, "charms", utils.ADDON_ID)
            ui.warnings(layout, "cs_charm_warnings", catalog.report.warnings)
            return
        row = layout.row(align=True)
        row.prop(state, "filter_collection", text="")
        row.prop(state, "filter_rarity", text="")
        layout.template_list("CSCHARM_UL_library", "", state, "items", state, "index", rows=6)
        ui.count(layout, len(state.items), registry.match_count(), "charms")

        charm = registry.selected_charm(context)
        if charm is not None:
            missing = charm.missing_files()
            ui.info(layout, "cs_charm_preview", charm.name, (
                (charm.collection, "OUTLINER_COLLECTION"),
                (charm.rarity_label, RARITY_ICONS.get(charm.rarity, "BLANK1")),
                (", ".join(charm.effects()), "SHADING_TEXTURE"),
                (f"Missing: {', '.join(missing[:3])}" if missing else "", "ERROR"),
            ), registry.preview_icon(charm))
        if slab.is_slab_charm(charm):
            draw_sticker_picker(layout, context)
        ui.warnings(layout, "cs_charm_warnings", catalog.report.warnings)


class CSCHARM_PT_placement(_Panel, bpy.types.Panel):
    bl_label = "Placement"
    bl_idname = "CSCHARM_PT_placement"

    def draw(self, context):
        layout = self.layout
        s = context.scene.cs_charm_place

        row = layout.row(align=True)
        sub = row.row(align=True)
        sub.enabled = not s.random_pattern
        sub.prop(s, "pattern")
        row.prop(s, "random_pattern", text="", icon="FILE_REFRESH")
        layout.row(align=True).prop(s, "size_mode", expand=True)
        col = layout.column(align=True)
        col.prop(s, "size_relative" if s.size_mode == "RELATIVE" else "scale")
        col.prop(s, "rotation")
        col.prop(s, "offset")
        layout.row(align=True).prop(s, "align", expand=True)
        layout.prop(s, "attach")
        if s.align == "HANG":
            layout.prop(s, "rest_on_surface")
        layout.prop(s, "physics")
        layout.operator("cs_charm.reset_placement", icon="LOOP_BACK")

        ui.primary(layout, "cs_charm.place_interactive", "Place Interactively", "RESTRICT_SELECT_OFF")
        col = layout.column(align=True)
        col.operator("cs_charm.spawn_at_cursor", text="Spawn at Cursor", icon="PIVOT_CURSOR")
        col.operator("cs_charm.spawn_on_selected", text="Spawn on Selected", icon="SNAP_FACE")


class CSCHARM_PT_active(_Panel, bpy.types.Panel):
    bl_label = "Active Charm"
    bl_idname = "CSCHARM_PT_active"

    @classmethod
    def poll(cls, context):
        return utils.is_charm(context.active_object)

    def draw(self, context):
        layout = self.layout
        obj = context.active_object
        state = obj.cs_charm
        charm = charm_of(obj)
        ui.head(layout, charm.name if charm else obj.name, "cs_charm.select_in_library")
        if charm is None:
            layout.label(text="Not in the current library (pattern still works)", icon="INFO")

        row = layout.row(align=True)
        row.prop(state, "pattern")
        row.operator("cs_charm.randomize_pattern", text="", icon="FILE_REFRESH")
        summary = []
        for mat in obj.data.materials if obj.data else ():
            spec = M.spec_from_material(mat)
            if spec is not None:
                summary += S.pattern_summary(spec, state.pattern)
        col = layout.column(align=True)
        col.active = False
        for label, value in summary:
            col.label(text=f"{label}: {S.format_value(label, value)}")
        if not summary:
            col.label(text="The pattern does not change this charm's look")

        if slab.is_slab(obj):
            self.draw_slab(layout, context, obj)

        body = ui.section(layout, "cs_charm_transform", "Transform")
        if body is not None:
            col = body.column(align=True)
            for name in ("scale", "rotation", "tilt", "lean", "offset"):
                col.prop(state, name)
            body.row(align=True).prop(state, "align", expand=True)
            if state.align == "HANG":
                body.prop(state, "rest_on_surface")
            body.operator("cs_charm.set_anchor", icon="PIVOT_CURSOR")

        body = ui.section(layout, "cs_charm_attachment", "Attachment")
        if body is not None:
            if state.target is not None and state.attach != "NONE":
                mode = "Parent" if state.attach == "PARENT" else "Child Of"
                body.label(text=f"Attached to {state.target.name} ({mode})", icon="LINKED")
            else:
                body.label(text="Not attached", icon="UNLINKED")
            row = body.row(align=True)
            row.operator("cs_charm.attach", text="Parent").mode = "PARENT"
            row.operator("cs_charm.attach", text="Child Of").mode = "CHILD_OF"
            row.operator("cs_charm.detach", text="", icon="X")

        body = ui.section(layout, "cs_charm_physics", "Physics", closed=True)
        if body is not None:
            self.draw_physics(body, obj)
        body = ui.section(layout, "cs_charm_material", "Material", closed=True)
        if body is not None:
            draw_materials(body, obj)
        ui.delete(layout, "cs_charm.delete", "Delete Charm")

    @staticmethod
    def draw_physics(layout, obj):
        state = obj.cs_charm
        if not state.physics:
            layout.prop(state, "physics_collide")
            layout.operator("cs_charm.add_physics", icon="PHYSICS")
            return
        layout.label(text="Physics on: play the timeline", icon="PLAY")
        if state.physics_collider is not None:
            layout.label(text=f"Collides with {state.target.name if state.target else 'target'}",
                         icon="MOD_PHYSICS")
        if obj.rigid_body is not None:
            col = layout.column(align=True)
            col.prop(obj.rigid_body, "linear_damping", text="Damping")
            col.prop(obj.rigid_body, "angular_damping", text="Swing Damping")
        layout.operator("cs_charm.remove_physics", icon="CANCEL")

    @staticmethod
    def draw_slab(layout, context, obj):
        state = obj.cs_charm
        box = layout.box()
        box.label(text="Sticker Slab", icon="IMAGE_RGB_ALPHA")
        sticker = slab.sticker_of(obj)
        if sticker is not None:
            _sticker_info(box, sticker)
            box.label(text=f"Serial (sticker kit): {sticker.serial()}")
        else:
            box.label(text="No sticker", icon="ERROR")
        row = box.row(align=True)
        row.operator("cs_charm.set_sticker", text="Use Picked Sticker", icon="FILE_REFRESH")
        row.operator("cs_charm.show_sticker", text="", icon="VIEWZOOM")
        box.prop(state, "sticker_wear", slider=True)
        box.prop(state, "label_text", text="", icon="FONT_DATA")
        if not state.label_text and sticker is not None:
            box.label(text=f"Label: {sticker.label_text()}")
        row = box.row(align=True)
        row.prop(state, "use_label_color", text="Custom Color")
        sub = row.row(align=True)
        sub.enabled = state.use_label_color
        sub.prop(state, "label_color", text="")


def draw_materials(layout, obj):
    layout.operator("cs_charm.reset_materials", icon="LOOP_BACK")
    found = False
    for mat in obj.data.materials if obj.data else ():
        nodes = M.parameter_nodes(mat)
        if not nodes:
            continue
        found = True
        box = layout.box()
        box.label(text=mat.name, icon="MATERIAL")
        for node in nodes:
            col = box.column(align=True)
            if node.name != S.NODE_MAIN:
                col.label(text=_NODE_TITLES.get(node.name, node.name))
            for sock in node.inputs:
                if sock.name in _TEXTURE_INPUTS or sock.is_linked or not hasattr(sock, "default_value"):
                    continue
                col.prop(sock, "default_value", text=sock.name)
    if not found:
        layout.label(text="Plain PBR material (no CS2 parameters)", icon="INFO")


classes = (CSCHARM_PT_library, CSCHARM_PT_placement, CSCHARM_PT_active)
