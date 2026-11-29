if "bpy" in locals():
    import importlib
    for _m in ("unity_yaml", "unity_assets", "shader_maps", "unity_scan", "package", "progress", "build", "importer", "matimport", "panel"):
        if _m in locals():
            importlib.reload(locals()[_m])

import bpy

_UPKGBLEND_ISSUES_URL = "https://github.com/nightmar3-xyu/UPKGBlend/issues"


class UPKGBLEND_OT_open_issues(bpy.types.Operator):
    """Open the UPKGBlend GitHub Issues page to report bugs"""
    bl_idname = "wm.upkgblend_open_issues"
    bl_label = "UPKGBlend: Report an Issue"
    bl_options = {"INTERNAL"}

    def execute(self, context):
        bpy.ops.wm.url_open(url=_UPKGBLEND_ISSUES_URL)
        return {"FINISHED"}


def _draw_upkgblend_issues_menu(self, context):
    self.layout.operator(
        UPKGBLEND_OT_open_issues.bl_idname,
        text="UPKGBlend: Report an Issue",
        icon="URL",
    )
from . import unity_yaml, unity_assets, shader_maps, unity_scan, package, progress, build, importer, matimport, panel


def register():
    bpy.utils.register_class(UPKGBLEND_OT_open_issues)
    bpy.types.TOPBAR_MT_help.append(_draw_upkgblend_issues_menu)
    progress.register()
    importer.register()
    matimport.register()
    panel.register()


def unregister():
    bpy.types.TOPBAR_MT_help.remove(_draw_upkgblend_issues_menu)
    bpy.utils.unregister_class(UPKGBLEND_OT_open_issues)
    panel.unregister()
    matimport.unregister()
    importer.unregister()
    progress.unregister()
