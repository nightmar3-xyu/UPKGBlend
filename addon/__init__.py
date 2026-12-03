# SPDX-License-Identifier: GPL-3.0-or-later
# UPKGBlend - Developed by N1GHTMAR3 | Version 1.3.63

import bpy
import os
import platform

# chunkr pixel font (5 rows). "#" = filled cell, "." = empty cell.
_GLYPHS = {
    "U": ("#.#", "#.#", "#.#", "#.#", "###"),
    "P": ("###", "#.#", "###", "#..", "#.."),
    "K": ("#.#", "#.#", "##.", "#.#", "#.#"),
    "G": ("###", "#..", "#..", "#.#", "###"),
    "B": ("###.", "#..#", "###.", "#..#", "###."),
    "L": ("#..", "#..", "#..", "#..", "###"),
    "E": ("###", "#..", "##.", "#..", "###"),
    "N": ("#..#", "##.#", "#.##", "#..#", "#..#"),
    "D": ("###.", "#..#", "#..#", "#..#", "###."),
}
_BLOCK = "\u2588"


def _render_title(text, cell_w):
    """Render text as beeg pixel blocks. cell_w = characters per pixel (2 or 3)."""
    rows = []
    for r in range(5):
        parts = []
        for ch in text:
            glyph = _GLYPHS[ch][r]
            parts.append("".join((_BLOCK if c == "#" else " ") * cell_w for c in glyph))
        rows.append((" " * cell_w).join(parts).rstrip())
    return rows


def _safe_print(line):
    try:
        print(line)
    except Exception:
        try:
            plain = line.replace(_BLOCK, "#")
            print(plain.encode("ascii", "replace").decode("ascii"))
        except Exception:
            pass


def _print_banner():
    """Print a startup banner to the system console."""
    try:
        folder = os.path.dirname(__file__)
        info = {}
        try:
            import tomllib
            with open(os.path.join(folder, "blender_manifest.toml"), "rb") as f:
                info = tomllib.load(f)
        except Exception:
            pass
        licenses = ", ".join(l.replace("SPDX:", "") for l in info.get("license", [])) or "GPL-3.0-or-later"

        # console banner size picker
        try:
            import shutil
            columns = shutil.get_terminal_size(fallback=(80, 24)).columns
        except Exception:
            columns = 80
        art = []
        for cell_w in (3, 2):
            rows = _render_title("UPKGBLEND", cell_w)
            if max(len(r) for r in rows) + 4 <= columns:
                art = rows
                break
        width = max([len(r) for r in art] + [62]) + 4
        wide = "=" * width
        thin = "-" * width

        lines = [wide, ""]
        lines += ["  " + r for r in art] if art else ["  U P K G B L E N D"]
        lines += [
            "",
            "  " + info.get("tagline", "Import .unitypackage files into Blender"),
            thin,
            "  Version  : " + str(info.get("version", "unknown")),
            "  Made By  : " + str(info.get("maintainer", "N1GHTMAR3")),
            "  License  : " + licenses,
            "  Blender  : " + ".".join(str(v) for v in bpy.app.version) + "  (" + platform.system() + ")",
            "  Got Bugs?: " + str(info.get("support", "")),
            "  Path     : " + folder,
            thin,
            "  Status   : Successfully Loaded. Drag a .unitypackage into the viewport!",
            wide,
        ]
        for line in lines:
            _safe_print(line)
    except Exception:
        pass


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
    _print_banner()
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
