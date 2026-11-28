#2026 UKPGBlend - ADDON DEVELOPED BY XYLON THE PROTOGEN - OFFICIAL V 1.3.55

#TOOLTIP PANEL

import bpy

from . import progress


class VIEW3D_PT_upkg_import_panel(bpy.types.Panel):
    bl_label = "UPKGBlend"
    bl_idname = "VIEW3D_PT_upkg_import_panel"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "UPKG Import"

    def draw(self, context):
        layout = self.layout
        prefs = context.preferences.addons[__package__].preferences

        col = layout.column(align=True)
        col.label(text="Import .unitypackage", icon="IMPORT")
        col.operator("import_scene.unitypackage_safe_fbx_bone_orient", text="Import .unitypackage")

        if progress.state["active"]:
            row = layout.row(align=True)
            row.progress(text=progress.state["text"], factor=progress.state["factor"], type='BAR')
            row.operator("upkg.cancel_import", text="", icon='X')

        box = layout.box()
        col = box.column(align=True)
        col.label(text="Unity material (.mat)", icon="MATERIAL")
        col.operator("import_scene.unity_material", text="Import .mat to selection")
        col.label(text="or drag a .mat into the viewport")

        box = layout.box()
        box.label(text="Drag & drop")
        box.prop(prefs, "drop_what_to_import_dialog", text="What to import popup")

        box = layout.box()
        box.label(text="Export folder")
        box.prop(prefs, "export_dir", text="")
        box.operator("upkg.open_export_folder", icon='FILE_FOLDER')


classes = (
    VIEW3D_PT_upkg_import_panel,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)