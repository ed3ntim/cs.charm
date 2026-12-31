# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# Copyright (c) 2026 ed3n
"""Operators: spawning (on the selected object / at the 3D cursor) and
editing spawned charms (pattern, attachment, physics, materials)."""

import bpy
from mathutils import Vector

from .. import utils
from ..kit import inspect_link
from ..library import patterns, registry, sticker_registry
from ..nodes import slab
from . import physics
from . import placement as P
from .spawn import (
    create_charm_object, pick_pattern, rebuild_materials, report_warnings, select_only,
)


def _spawn(op, context, location, normal, target, charm=None, pattern=None):
    charm = charm or registry.selected_charm(context)
    if charm is None:
        op.report({"ERROR"}, "No charm selected in the library")
        return None
    settings = context.scene.cs_charm_place
    try:
        obj, warnings = create_charm_object(context, charm, pick_pattern(settings) if pattern is None else pattern)
    except RuntimeError as exc:
        op.report({"ERROR"}, str(exc))
        return None
    P.place(obj, location, normal, settings, target)
    if settings.physics:
        context.view_layer.update()
        physics.add_physics(context, obj)
    select_only(context, obj)
    report_warnings(op, warnings)
    return obj


def _spawn_at_cursor(op, context, charm=None, pattern=None):
    cursor = context.scene.cursor
    # The cursor's -Y axis is the "surface normal" the charm faces along.
    normal = cursor.matrix.to_3x3() @ Vector((0.0, -1.0, 0.0))
    active = context.active_object
    target = active if active is not None and active.select_get() and not utils.is_charm(active) \
        and not utils.is_helper(active) else None
    return _spawn(op, context, cursor.location.copy(), normal, target, charm, pattern)


class CSCHARM_OT_spawn_on_selected(bpy.types.Operator):
    """Attach the library charm to the active mesh, at the surface point closest to the 3D cursor"""
    bl_idname = "cs_charm.spawn_on_selected"
    bl_label = "Spawn on Selected"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return (context.mode == "OBJECT" and obj is not None and obj.type == "MESH"
                and not utils.is_charm(obj))

    def execute(self, context):
        target = context.active_object
        hit = P.closest_surface_point(target, context.scene.cursor.location, context)
        if hit is None:
            self.report({"ERROR"}, "Could not find a surface point on the active object")
            return {"CANCELLED"}
        obj = _spawn(self, context, hit[0], hit[1], target)
        return {"FINISHED"} if obj else {"CANCELLED"}


class CSCHARM_OT_spawn_at_cursor(bpy.types.Operator):
    """Spawn the library charm with its attachment point at the 3D cursor (manual mode).
    Attaches to the active object if one is selected and Attach is not None"""
    bl_idname = "cs_charm.spawn_at_cursor"
    bl_label = "Manual (at Cursor)"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT"

    def execute(self, context):
        return {"FINISHED"} if _spawn_at_cursor(self, context) else {"CANCELLED"}


class CSCHARM_OT_import_inspect(bpy.types.Operator):
    """Spawn the charm of a CS2 inspect link with its pattern at the 3D cursor, a Sticker Slab with its sticker"""
    bl_idname = "cs_charm.import_inspect"
    bl_label = "Import Inspect Link"
    bl_options = {"REGISTER", "UNDO"}

    link: bpy.props.StringProperty(name="Link", description="Inspect link, console command or hex data")

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT"

    def execute(self, context):
        try:
            item = inspect_link.parse_item(self.link)
        except inspect_link.LinkError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        if item["defindex"] not in (inspect_link.DEF_CHARM, inspect_link.DEF_SLAB):
            self.report({"ERROR"}, inspect_link.other_addon(item, "cs.charm"))
            return {"CANCELLED"}
        keychain = item["keychains"][0] if item["keychains"] else {}
        charms = registry.get_catalog().charms
        def_index = keychain.get("id", 0)
        if item["defindex"] == inspect_link.DEF_SLAB:
            charm = next((c for c in charms if slab.is_slab_charm(c)), None)
        else:
            charm = next((c for c in charms if def_index and c.def_index == def_index), None)
        if charm is None:
            self.report({"ERROR"}, f"Charm {def_index} is not in the library (highlight charms are not supported)")
            return {"CANCELLED"}
        state = context.window_manager.cs_charm
        picked, kit = state.sticker_id, 0
        if slab.is_slab_charm(charm):
            # New slabs take the picked sticker: pick the one of the link for this spawn.
            kit = keychain.get("sticker") or (item["stickers"][0].get("id", 0) if item["stickers"] else 0)
            sticker = next((s for s in sticker_registry.get_library().stickers if kit and s.kit_id == kit), None)
            state.sticker_id = sticker.id if sticker else ""
            if kit and sticker is None:
                self.report({"WARNING"}, f"Sticker {kit} is not in the sticker library")
        try:
            obj = _spawn_at_cursor(self, context, charm, min(keychain.get("pattern", 0), patterns.PATTERN_MAX))
        finally:
            state.sticker_id = picked
        return {"FINISHED"} if obj else {"CANCELLED"}


class _CharmOperator:
    """Acts on the active charm only, never on other selected charms."""

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT" and utils.active_charm(context) is not None


class CSCHARM_OT_randomize_pattern(_CharmOperator, bpy.types.Operator):
    """Give the active charm a random pattern"""
    bl_idname = "cs_charm.randomize_pattern"
    bl_label = "Random Pattern"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        utils.active_charm(context).cs_charm.pattern = patterns.random_pattern()
        return {"FINISHED"}


class CSCHARM_OT_reset_materials(_CharmOperator, bpy.types.Operator):
    """Rebuild the materials of the active charm from the library (discards manual changes)"""
    bl_idname = "cs_charm.reset_materials"
    bl_label = "Reset Materials"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        try:
            warnings = rebuild_materials(utils.active_charm(context))
        except RuntimeError:
            self.report({"WARNING"}, "Charm not found in the library")
            return {"CANCELLED"}
        report_warnings(self, warnings)
        return {"FINISHED"}


class CSCHARM_OT_attach(bpy.types.Operator):
    """Attach the active charm to the surface it was placed on, or attach the selected charms to the active object (keeps their position)"""
    bl_idname = "cs_charm.attach"
    bl_label = "Attach"
    bl_options = {"REGISTER", "UNDO"}

    mode: bpy.props.EnumProperty(name="Mode", items=[
        ("PARENT", "Parent", "Parent to the target"),
        ("CHILD_OF", "Child Of", "Child Of constraint to the target"),
    ], default="PARENT")

    @staticmethod
    def _jobs(context):
        """[(charm, target)]: the active charm and its own surface, or the
        selected charms and a non-charm active object."""
        active = context.active_object
        charm = utils.active_charm(context)
        if charm is not None:
            target = charm.cs_charm.target or charm.cs_charm.surface
            return [(charm, target)] if target is not None else []
        if active is None or utils.is_helper(active):
            return []
        return [(obj, active) for obj in utils.selected_charms(context)]

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT" and bool(cls._jobs(context))

    def execute(self, context):
        for obj, target in self._jobs(context):
            if obj.cs_charm.physics:
                physics.remove_physics(context, obj)
            P.adopt_current_transform(obj)
            P.attach(obj, target, self.mode)
        return {"FINISHED"}


class CSCHARM_OT_detach(_CharmOperator, bpy.types.Operator):
    """Detach the active charm from its target (keeps its position)"""
    bl_idname = "cs_charm.detach"
    bl_label = "Detach"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obj = utils.active_charm(context)
        if obj.cs_charm.physics:
            physics.remove_physics(context, obj)
        P.attach(obj, None, "NONE")
        return {"FINISHED"}


class CSCHARM_OT_set_anchor(_CharmOperator, bpy.types.Operator):
    """Use the active charm's current position as its attachment point (after moving it with G)"""
    bl_idname = "cs_charm.set_anchor"
    bl_label = "Set Anchor from Position"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obj = utils.active_charm(context)
        P.adopt_current_transform(obj)
        P.update_transform(obj)
        return {"FINISHED"}


class CSCHARM_OT_add_physics(_CharmOperator, bpy.types.Operator):
    """Let the active charm swing from its attachment point (rigid body pendulum). Play the timeline to simulate"""
    bl_idname = "cs_charm.add_physics"
    bl_label = "Add Physics"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obj = utils.active_charm(context)
        if not obj.cs_charm.physics:
            if not obj.cs_charm.placed:
                P.store_anchor(obj, obj.matrix_world.translation, Vector((0.0, -1.0, 0.0)))
                obj.cs_charm.placed = True
            physics.add_physics(context, obj)
        self.report({"INFO"}, "Physics on: play the timeline to simulate")
        return {"FINISHED"}


class CSCHARM_OT_remove_physics(_CharmOperator, bpy.types.Operator):
    """Remove the swing physics and re-attach the active charm as before"""
    bl_idname = "cs_charm.remove_physics"
    bl_label = "Remove Physics"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obj = utils.active_charm(context)
        if obj.cs_charm.physics:
            physics.remove_physics(context, obj)
        return {"FINISHED"}


class CSCHARM_OT_delete(_CharmOperator, bpy.types.Operator):
    """Delete the active charm including its physics helpers"""
    bl_idname = "cs_charm.delete"
    bl_label = "Delete Charm"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        physics.delete_charm(context, utils.active_charm(context))
        return {"FINISHED"}


class CSCHARM_OT_reset_placement(bpy.types.Operator):
    """Reset the placement settings to their defaults"""
    bl_idname = "cs_charm.reset_placement"
    bl_label = "Reset to Defaults"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        settings = context.scene.cs_charm_place
        for prop in settings.bl_rna.properties:
            if prop.identifier != "rna_type" and not prop.is_readonly:
                settings.property_unset(prop.identifier)
        return {"FINISHED"}


classes = (
    CSCHARM_OT_import_inspect,
    CSCHARM_OT_spawn_on_selected,
    CSCHARM_OT_spawn_at_cursor,
    CSCHARM_OT_randomize_pattern,
    CSCHARM_OT_reset_materials,
    CSCHARM_OT_attach,
    CSCHARM_OT_detach,
    CSCHARM_OT_set_anchor,
    CSCHARM_OT_add_physics,
    CSCHARM_OT_remove_physics,
    CSCHARM_OT_delete,
    CSCHARM_OT_reset_placement,
)
