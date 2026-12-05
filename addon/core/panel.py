# SPDX-License-Identifier: GPL-3.0-or-later
# UPKGBlend - Developed by N1GHTMAR3 | Version 1.3.62

#TOOLTIP PANEL

import bpy

ADDON_PACKAGE = __package__.rsplit(".", 1)[0]

from . import progress
from .addon_utils import get_preferences


class VIEW3D_PT_upkg_import_panel(bpy.types.Panel):
    bl_label = "UPKGBlend"
    bl_idname = "VIEW3D_PT_upkg_import_panel"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "UPKG Import"

    def draw(self, context):
        layout = self.layout
        prefs = get_preferences(context)
        if prefs is None:
            layout.label(text="UPKGBlend preferences are initializing...", icon="INFO")
            return

        col = layout.column(align=True)
        col.label(text="Click Import, or drag a .unitypackage", icon="IMPORT")
        col.label(text="into the 3D viewport.")
        col.operator("import_scene.unitypackage_safe_fbx_bone_orient", text="Import .unitypackage")

        if progress.state["active"]:
            row = layout.row(align=True)
            row.progress(text=progress.state["text"], factor=progress.state["factor"], type='BAR')
            row.operator("upkg.cancel_import", text="", icon='X')

        if prefs.experimental_features:
            box = layout.box()
            col = box.column(align=True)
            col.label(text="Experimental", icon="EXPERIMENTAL")
            col.label(text="Loose Unity material (.mat)", icon="MATERIAL")
            col.operator("import_scene.unity_material", text="Import .mat to selection")
            col.label(text="or drag a .mat into the viewport")

        box = layout.box()
        box.label(text="Drag & drop")
        box.prop(prefs, "drop_what_to_import_dialog", text="What to import popup")

        box = layout.box()
        box.label(text="Export folder")
        box.prop(prefs, "export_dir", text="")
        if not prefs.export_dir:
            box.label(text="Choose a folder before importing.", icon='ERROR')
        box.operator("upkg.open_export_folder", icon='FILE_FOLDER')

        layout.operator("wm.upkgblend_open_issues", icon='URL')


classes = (
    VIEW3D_PT_upkg_import_panel,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)