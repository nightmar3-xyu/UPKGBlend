# SPDX-License-Identifier: GPL-3.0-or-later
# UPKGBlend - Developed by N1GHTMAR3 | Version 1.3.64

import bpy


_UPKGBLEND_ISSUES_URL = "https://github.com/nightmar3-xyu/UPKGBlend/issues"


class UPKGBlend_OT_open_issues(bpy.types.Operator):
    """Report a bug or ask for help on GitHub"""
    bl_idname = "wm.upkgblend_open_issues"
    bl_label = "Report an Issue"
    bl_options = {"INTERNAL"}

    def execute(self, context):
        bpy.ops.wm.url_open(url=_UPKGBLEND_ISSUES_URL)
        return {"FINISHED"}


from . import core


def register():
    bpy.utils.register_class(UPKGBlend_OT_open_issues)
    core.progress.register()
    core.importer.register()
    core.matimport.register()
    core.panel.register()


def unregister():
    bpy.utils.unregister_class(UPKGBlend_OT_open_issues)
    core.panel.unregister()
    core.matimport.unregister()
    core.importer.unregister()
    core.progress.unregister()
