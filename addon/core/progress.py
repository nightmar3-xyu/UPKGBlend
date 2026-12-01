# SPDX-License-Identifier: GPL-3.0-or-later
# UPKGBlend - Developed by N1GHTMAR3 | Version 1.3.62
# UPKGBlend - status bar progress ("Importing") with a cancel button.
# Draws a progress bar in Blender's bottom status bar, the same place the render job bar appears.
# Requires UILayout.progress (Blender 4.0+).

import bpy

state = {
    "active": False,
    "factor": 0.0,
    "text": "Importing",
    "cancel": False,
}


def begin():
    state.update(active=True, factor=0.0, text="Importing", cancel=False)
    redraw()


def update(factor, text):
    state["factor"] = max(0.0, min(1.0, factor))
    state["text"] = text


def end():
    state.update(active=False, factor=0.0, cancel=False)
    redraw()


def redraw():
    wm = bpy.context.window_manager
    for win in wm.windows:
        for area in win.screen.areas:
            if area.type == 'STATUSBAR':
                area.tag_redraw()


def draw_statusbar(self, context):
    if not state["active"]:
        return
    layout = self.layout
    row = layout.row(align=True)
    bar = row.row(align=True)
    bar.ui_units_x = 18
    bar.progress(text=state["text"], factor=state["factor"], type='BAR')
    row.operator("upkg.cancel_import", text="", icon='X', emboss=False)


class UPKG_OT_cancel_import(bpy.types.Operator):
    bl_idname = "upkg.cancel_import"
    bl_label = "Cancel Import"
    bl_description = "Stop the running unitypackage import"

    def execute(self, context):
        state["cancel"] = True
        return {'FINISHED'}


def register():
    bpy.utils.register_class(UPKG_OT_cancel_import)
    bpy.types.STATUSBAR_HT_header.append(draw_statusbar)


def unregister():
    bpy.types.STATUSBAR_HT_header.remove(draw_statusbar)
    bpy.utils.unregister_class(UPKG_OT_cancel_import)
