# SPDX-License-Identifier: GPL-3.0-or-later
# UPKGBlend - standalone Unity .mat import (v1.3.56).
#
# Select one or more objects, then drag a .mat file into the 3D viewport (or use File > Import > Unity Material,
# or the button in the UPKG Import panel). The .mat is converted to Blender nodes with the same converter the
# .unitypackage import uses (build.build_material) and put on the selected objects.
#
# This is separate from the .unitypackage import, which is not affected by anything in this file.
#
# Performance / safety: the work runs on a timer in small steps like the package import. The only disk search is
# unity_scan.MetaSearch (reads .meta headers, widens outwards from the .mat, hard file limit, cancellable).
# No bpy.ops file scans, no pixel loading beyond Blender's normal lazy image load.

import os
import shutil
import time
import traceback

import bpy

ADDON_PACKAGE = __package__.rsplit(".", 1)[0]
from bpy.props import EnumProperty, StringProperty, CollectionProperty
from bpy_extras.io_utils import ImportHelper

from . import build, package, progress, unity_scan
from .addon_utils import get_addon, get_preferences
from . import unity_assets as ua

_JOB = None

SHAPE_TYPES = ('MESH', 'CURVE', 'SURFACE', 'FONT', 'META')
BUILTIN_SHADER_GUIDS = {ua.STANDARD_SHADER_GUID, "0000000000000000e000000000000000"}


def busy():
    return _JOB is not None


def _export_root(prefs):
    return bpy.path.abspath(prefs.export_dir) if prefs.export_dir else ""


# ================================================================== the job
class MatJob:
    def __init__(self, paths, obj_names, mode, extra_dir, prefs):
        self.paths = paths
        self.obj_names = obj_names
        self.mode = mode
        self.extra_dir = extra_dir
        self.parents = bool(prefs.mat_search_parents)
        self.max_files = int(prefs.mat_search_limit)
        self.export_root = _export_root(prefs)
        self.gen = self._run()
        self.cancelled = False
        self.found = {}
        self.images = {}      # guid -> bpy Image or None (looked up once per texture)
        self.problems = {}    # (reason, what) -> {material names}
        self.errors = []
        self.items = []       # [(path, parsed material, Blender material)]
        self.applied = 0
        self.truncated = False
        self.cur = ""

    def log(self, msg):
        pass

    def _problem(self, reason, what):
        self.problems.setdefault((reason, what), set()).add(self.cur or "?")

    # ---- texture / shader lookup (dictionary hits - the disk search already happened)
    def _image_for(self, guid):
        g = (guid or "").lower()
        if g in self.images:
            return self.images[g]
        img = None
        path = self.found.get(g)
        if not path:
            self._problem("texture not found near the .mat (try the 'Texture folder' option)", g)
        else:
            ext = os.path.splitext(path)[1].lower()
            if ext in package.IMAGE_EXT:
                try:
                    img = bpy.data.images.load(path, check_existing=True)  # lazy: pixels are read when first drawn
                except RuntimeError as ex:
                    self._problem("Blender could not load the texture (%s)" % ex, path)
            elif ext in package.PSD_EXT:
                self._keep_psd(path)
            else:
                self._problem("Blender cannot read this texture format (%s)" % (ext or "?"), path)
        self.images[g] = img
        return img

    def _keep_psd(self, path):
        """Photoshop files are not converted: just stored in the export folder."""
        dest_dir = os.path.join(self.export_root, "Unity Materials")
        try:
            os.makedirs(dest_dir, exist_ok=True)
            dest = os.path.join(dest_dir, os.path.basename(path))
            if not os.path.isfile(dest) or os.path.getsize(dest) != os.path.getsize(path):
                shutil.copy2(path, dest)
            self._problem("Photoshop file copied to the export folder as .psd (Blender cannot display it)", dest)
        except OSError as ex:
            self._problem("Photoshop file could not be copied (%s)" % ex, path)

    def _shader_name(self, guid):
        if not guid:
            return None
        if guid.lower() == ua.STANDARD_SHADER_GUID:
            return "Standard"
        p = self.found.get(guid.lower())
        if p and p.lower().endswith(".shader"):
            return ua.shader_name_from_file(p)
        return None

    # ---- generator
    def _run(self):
        n = len(self.paths)
        parsed = []
        for i, p in enumerate(self.paths):
            progress.update(0.05 * (i + 1) / n, "Reading " + os.path.basename(p))
            yield
            try:
                md = ua.parse_material(p)
            except Exception as ex:
                traceback.print_exc()
                md = None
                self.errors.append("%s: %s" % (os.path.basename(p), ex))
                continue
            if md is None:
                self.errors.append("%s: not a text-serialized material (in Unity set Project Settings > Editor > "
                                   "Asset Serialization to Force Text and re-save it)" % os.path.basename(p))
                continue
            parsed.append((p, md))
        if not parsed:
            return

        # find the textures (and shader files, if they happen to be close by) behind the GUIDs
        need = {t["guid"] for _, md in parsed for t in md["tex"].values()}
        shaders = {md["shader_guid"] for _, md in parsed
                   if md["shader_guid"] and md["shader_guid"].lower() not in BUILTIN_SHADER_GUIDS}
        search = unity_scan.MetaSearch(
            sorted({os.path.dirname(os.path.abspath(p)) for p, _ in parsed}), need, optional=shaders,
            extra_roots=[self.extra_dir] if self.extra_dir else [], parents=self.parents,
            max_files=self.max_files)
        if search.needed:
            for _ in search.run():
                progress.update(0.05 + 0.55 * min(search.checked / float(self.max_files), 1.0),
                                "Looking for textures (%d files checked)" % search.checked)
                yield
                if self.cancelled:
                    return
        self.found = dict(search.found)
        self.truncated = search.truncated

        # convert, one material per step
        for i, (p, md) in enumerate(parsed):
            if self.cancelled:
                return
            self.cur = md["name"]
            progress.update(0.6 + 0.3 * i / len(parsed), "Converting " + md["name"])
            yield
            try:
                mat = build.build_material(md, self._image_for, self._shader_name(md["shader_guid"]))
            except Exception as ex:
                traceback.print_exc()
                self.errors.append("%s: %s" % (os.path.basename(p), ex))
                continue
            mat["upkg_standalone"] = 1
            mat["upkg_path"] = p
            mat.use_fake_user = True  # survives even if no object ends up using it
            self.items.append((p, md, mat))
            yield

        progress.update(0.95, "Applying to selection")
        yield
        self._apply()

    # ---- applying
    def _targets(self):
        out = []
        for name in self.obj_names:
            ob = bpy.data.objects.get(name)
            if ob is None or ob.type not in SHAPE_TYPES or ob.data is None:
                continue
            if ob.library or getattr(ob.data, "library", None):
                self.errors.append("%s: linked from a library, cannot change its materials" % name)
                continue
            out.append(ob)
        return out

    @staticmethod
    def _set_slot(ob, idx, mat):
        """Put mat in slot idx; returns the material that was replaced (or None)."""
        slot = ob.material_slots[idx]
        old = slot.material
        slot.material = mat
        return old

    def _apply(self):
        targets = self._targets()
        replaced = []
        for ob in targets:
            try:
                if len(self.items) == 1:
                    self._apply_one(ob, self.items[0][2], replaced)
                else:
                    self._apply_many(ob, replaced)
            except Exception as ex:
                traceback.print_exc()
                self.errors.append("%s: %s" % (ob.name, ex))
        for old in replaced:
            try:
                if old is None or not old.get("upkg_standalone") or self._is_new(old):
                    continue
                if old.users - (1 if old.use_fake_user else 0) == 0:  # a leftover from an earlier .mat import
                    bpy.data.materials.remove(old)
            except ReferenceError:
                pass

    def _is_new(self, mat):
        return any(m is mat for _, _, m in self.items)

    def _apply_one(self, ob, mat, replaced):
        mats = ob.data.materials
        if len(ob.material_slots) == 0 or self.mode == 'NEW_SLOT':
            mats.append(mat)
            ob.active_material_index = len(ob.material_slots) - 1
        elif self.mode == 'ALL_SLOTS':
            for i in range(len(ob.material_slots)):
                replaced.append(self._set_slot(ob, i, mat))
        else:
            idx = min(max(ob.active_material_index, 0), len(ob.material_slots) - 1)
            replaced.append(self._set_slot(ob, idx, mat))
        self.applied += 1

    def _apply_many(self, ob, replaced):
        """Several .mat files: match them to slots by material name first, then fill the remaining slots in order."""
        mats = ob.data.materials
        if len(ob.material_slots) == 0:
            for _, _, m in self.items:
                mats.append(m)
            self.applied += 1
            return
        by_key = {}
        for _, md, m in self.items:
            by_key.setdefault(build.norm_name(md["name"]), m)
            by_key.setdefault(build.norm_name(os.path.splitext(os.path.basename(m["upkg_path"]))[0]), m)
        used, free = set(), []
        for i, slot in enumerate(ob.material_slots):
            cur = slot.material
            m = by_key.get(build.norm_name(cur.name)) if cur is not None else None
            if m is not None:
                replaced.append(self._set_slot(ob, i, m))
                used.add(id(m))
            else:
                free.append(i)
        rest = [m for _, _, m in self.items if id(m) not in used]
        for i, m in zip(free, rest):
            replaced.append(self._set_slot(ob, i, m))
            used.add(id(m))
        for m in rest[len(free):]:
            mats.append(m)
        self.applied += 1

    # ---- wrap up
    def report_text(self):
        lines = list(self.errors)
        if self.truncated:
            lines.append("Texture search stopped after %d files (limit in the add-on preferences)" % self.max_files)
        if self.problems:
            lines.append("")
            lines.append("==== Textures that could not be linked (%d) ====" % len(self.problems))
            for (reason, what), mats in sorted(self.problems.items()):
                lines.append("%s: %s   [used by: %s]" % (reason, what, ", ".join(sorted(mats)[:6])))
        return "\n".join(lines)

    def finish(self, error=False):
        progress.end()
        if self.cancelled:
            msg = "UPKGBlend: .mat import cancelled"
        elif error:
            msg = "UPKGBlend: .mat import failed, see the system console"
        else:
            msg = "UPKGBlend: converted %d material(s), applied to %d object(s)" % (len(self.items), self.applied)
            if not self.applied and self.items:
                msg += " (nothing selected - material kept, assign it yourself)"
            issues = len(self.problems) + len(self.errors)
            if issues:
                msg += " - %d problem(s), see Text editor > UPKG material report" % issues
                try:
                    txt = bpy.data.texts.get("UPKG material report") or bpy.data.texts.new("UPKG material report")
                    txt.clear()
                    txt.write(self.report_text())
                except Exception:
                    traceback.print_exc()
        from .importer import _status_text
        _status_text(msg)


# ============================================================ timer driver
def _tick():
    global _JOB
    job = _JOB
    if job is None:
        return None
    if progress.state["cancel"]:
        job.cancelled = True
    if job.cancelled:
        job.finish()
        _JOB = None
        return None
    t0 = time.perf_counter()
    try:
        while True:
            next(job.gen)
            if time.perf_counter() - t0 > 0.05:
                break
    except StopIteration:
        job.finish(error=False)
        _JOB = None
        return None
    except Exception:
        traceback.print_exc()
        job.finish(error=True)
        _JOB = None
        return None
    if job.cancelled:  # cancelled from inside a step
        job.finish()
        _JOB = None
        return None
    progress.redraw()
    return 0.01


# ============================================================ operator
class UPKG_OT_import_unity_material(bpy.types.Operator, ImportHelper):
    bl_idname = "import_scene.unity_material"
    bl_label = "Unity Material (.mat)"
    bl_description = "Convert a Unity .mat file into a Blender material on the selected objects"
    filename_ext = ".mat"
    filter_glob: StringProperty(default="*.mat", options={'HIDDEN'})

    files: CollectionProperty(type=bpy.types.OperatorFileListElement, options={'HIDDEN', 'SKIP_SAVE'})
    directory: StringProperty(subtype='DIR_PATH', options={'HIDDEN', 'SKIP_SAVE'})

    apply_mode: EnumProperty(
        name="Apply to",
        items=(
            ('ACTIVE_SLOT', "Active material slot", "Replace the material in the active slot (adds one if the object has none)"),
            ('ALL_SLOTS', "All material slots", "Replace every material slot with this material"),
            ('NEW_SLOT', "New material slot", "Keep the existing materials and add this one as a new slot"),
        ),
        default='ACTIVE_SLOT',
        description="Where to put the material. With several .mat files, they are matched by name",
    )
    texture_folder: StringProperty(
        name="Texture folder", subtype='DIR_PATH', default="",
        description="Optional folder to check first for textures. The .mat's own folder is always searched",
    )

    def draw(self, context):
        lay = self.layout
        lay.prop(self, "apply_mode")
        lay.prop(self, "texture_folder")

    def invoke(self, context, event):
        if self.filepath or self.files:
            return self.execute(context)
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    @classmethod
    def poll(cls, context):
        addon = get_addon(context)
        return bool(addon and addon.preferences.experimental_features)

    def execute(self, context):
        global _JOB
        addon = get_addon(context)
        if not addon or not addon.preferences.experimental_features:
            self.report({'WARNING'}, "Enable experimental features in UPKGBlend Preferences to use loose .mat import")
            return {'CANCELLED'}
        if _JOB is not None or progress.state["active"]:
            self.report({'ERROR'}, "An UPKGBlend import is already running")
            return {'CANCELLED'}
        if self.files and self.directory:
            paths = [os.path.join(self.directory, f.name) for f in self.files if f.name]
        else:
            paths = [self.filepath]
        paths = [p for p in paths if p and p.lower().endswith(".mat") and os.path.isfile(p)]
        if not paths:
            self.report({'ERROR'}, "No .mat file selected")
            return {'CANCELLED'}
        names = [o.name for o in context.selected_objects if o.type in SHAPE_TYPES]
        prefs = get_preferences(context)
        if prefs is None:
            self.report({'ERROR'}, "UPKGBlend preferences are not ready. Please retry in a moment.")
            return {'CANCELLED'}
        if not _export_root(prefs):
            self.report({'ERROR'}, "Choose an Export Folder in the UPKGBlend preferences before importing.")
            return {'CANCELLED'}
        extra = bpy.path.abspath(self.texture_folder) if self.texture_folder else ""
        _JOB = MatJob(paths, names, self.apply_mode, extra, prefs)
        progress.begin()
        bpy.app.timers.register(_tick, first_interval=0.05)
        if names:
            self.report({'INFO'}, "Converting in the background - progress is shown in the status bar")
        else:
            self.report({'WARNING'}, "No object selected: the material will be created but not assigned")
        return {'FINISHED'}


class IO_FH_unity_material(bpy.types.FileHandler):
    bl_idname = "IO_FH_unity_material"
    bl_label = "Unity Material"
    bl_import_operator = "import_scene.unity_material"
    bl_file_extensions = ".mat"

    @classmethod
    def poll_drop(cls, context):
        addon = get_addon(context)
        return bool(addon and addon.preferences.experimental_features and
                    context.area is not None and context.area.type == 'VIEW_3D')


def menu_func_import(self, context):
    addon = get_addon(context)
    if addon and addon.preferences.experimental_features:
        self.layout.operator(UPKG_OT_import_unity_material.bl_idname, text="Unity Material (.mat)")


classes = (
    UPKG_OT_import_unity_material,
    IO_FH_unity_material,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.TOPBAR_MT_file_import.append(menu_func_import)


def unregister():
    global _JOB
    if bpy.app.timers.is_registered(_tick):
        bpy.app.timers.unregister(_tick)
    if _JOB is not None:
        _JOB.cancelled = True
        _JOB = None
    bpy.types.TOPBAR_MT_file_import.remove(menu_func_import)
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
