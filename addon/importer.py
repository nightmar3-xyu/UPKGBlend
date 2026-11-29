#2026 UKPGBlend - ADDON DEVELOPED BY XYLON THE PROTOGEN - OFFICIAL V 1.3.55

import json
import os
import posixpath
import re
import shutil
import tempfile
import time
import traceback

import bpy
from bpy.props import BoolProperty, CollectionProperty, EnumProperty, FloatProperty, IntProperty, StringProperty
import bpy.utils.previews
from bpy_extras.io_utils import ImportHelper

from . import build, package, progress
from . import unity_assets as ua
from . import shader_maps as sm

_JOB = None
_PENDING_DROP = None
_PREVIEW_COLLECTION = None
_MAT_ENUM_ITEMS = []
_TEX_ENUM_ITEMS = []
_THUMB_TEMP_DIR = None

_PICKER_STATE = {
    "package_name": "",
    "tab": "SCENES",
    "scenes": [],
    "prefabs": [],
    "models": [],
    "materials": [],
    "textures": [],
    "lights": [],
    "anims": [],
    "mat_count": 0,
    "tex_count": 0,
    "anim_count": 0,
    "audio_count": 0,
    "light_count": 0,
    "camera_count": 0,
    "mat_picker_touched": False,
    "confirmed": False,
    "cancelled": False,
}

OPT_NAMES = (
    "import_models", "convert_materials", "import_prefabs", "import_scenes", "import_animations",
    "export_audio", "export_other", "use_collections", "skip_existing", "name_match_materials",
    "choose_folders", "path_filter",
    "automatic_bone_orientation", "global_scale", "ignore_leaf_bones", "fbx_use_anim",
)

WHAT_TO_IMPORT_NAMES = (
    "import_models", "convert_materials", "import_prefabs", "import_scenes",
    "import_animations", "export_audio", "export_other",
)


def _export_root_from_prefs(prefs):
    return bpy.path.abspath(prefs.export_dir) if prefs.export_dir else os.path.expanduser("~/unity_assets_exported")


def _reset_preview_cache():
    global _PREVIEW_COLLECTION, _MAT_ENUM_ITEMS, _TEX_ENUM_ITEMS, _THUMB_TEMP_DIR
    if _PREVIEW_COLLECTION is not None:
        try:
            _PREVIEW_COLLECTION.clear()
        except Exception:
            pass
    if _THUMB_TEMP_DIR:
        shutil.rmtree(_THUMB_TEMP_DIR, ignore_errors=True)
        _THUMB_TEMP_DIR = None
    _MAT_ENUM_ITEMS = []
    _TEX_ENUM_ITEMS = []


def _ensure_preview_collection():
    global _PREVIEW_COLLECTION
    if _PREVIEW_COLLECTION is None:
        _PREVIEW_COLLECTION = bpy.utils.previews.new()
    return _PREVIEW_COLLECTION


def _mat_enum_items(self, context):
    return _MAT_ENUM_ITEMS or [("NONE", "None", "No materials found", 0, 0)]


def _tex_enum_items(self, context):
    return _TEX_ENUM_ITEMS or [("NONE", "None", "No textures found", 0, 0)]


def _on_mat_gallery_select(self, context):
    _PICKER_STATE["mat_picker_touched"] = True
    chosen = getattr(self, "mat_gallery", "")
    for it in self.materials:
        if it.guid == chosen:
            it.selected = True


def _start_job(context, paths, opts, selected_guids=None):
    global _JOB
    prefs = context.preferences.addons[__package__].preferences
    root = _export_root_from_prefs(prefs)
    full_opts = {n: getattr(context.window_manager.upkg_import_defaults, n, True) for n in OPT_NAMES}
    full_opts.update(opts)
    full_opts["auto_link"] = prefs.auto_link_materials
    full_opts["cleanup_orphans"] = prefs.cleanup_orphans
    _JOB = Job(paths, full_opts, root, scene=context.scene, selected_guids=selected_guids)
    progress.begin()
    bpy.app.timers.register(_tick, first_interval=0.05)


def _preview_package(fp, load_thumbnails=True):
    """Lightweight pre-scan of a .unitypackage for the Stage 2 asset picker."""
    global _MAT_ENUM_ITEMS, _TEX_ENUM_ITEMS, _THUMB_TEMP_DIR
    _reset_preview_cache()
    pcoll = _ensure_preview_collection() if load_thumbnails else None
    thumb_dir = tempfile.mkdtemp(prefix="upkg_thumbs_") if load_thumbnails else None
    _THUMB_TEMP_DIR = thumb_dir
    temp = tempfile.mkdtemp(prefix="upkg_preview_")
    scenes, prefabs, models = [], [], []
    mat_rows, tex_rows, light_names, anim_names = [], [], [], []
    mat_count = tex_count = anim_count = audio_count = 0
    light_count = camera_count = 0
    mat_enum, tex_enum = [], []

    def _load_icon(key_prefix, guid, src_path, ext):
        if not (load_thumbnails and pcoll is not None and thumb_dir is not None):
            return 0
        if not src_path or not os.path.isfile(src_path):
            return 0
        safe_name = re.sub(r"[^A-Za-z0-9_.-]", "_", "%s_%s%s" % (key_prefix, guid, ext or ".png"))
        tpath = os.path.join(thumb_dir, safe_name)
        try:
            shutil.copy2(src_path, tpath)
            prev = pcoll.load("%s_%s" % (key_prefix, guid), tpath, 'IMAGE')
            return prev.icon_id
        except Exception:
            return 0

    try:
        for _ in package.extract_iter(fp, temp):
            pass
        entries = package.scan(temp)
        for guid, e in sorted(entries.items(), key=lambda kv: kv[1].unity_path.lower()):
            if e.kind in ("scene", "prefab"):
                pdata = ua.parse_prefab(e.asset)
                nodes = pdata["nodes"] if pdata else []
                l_nodes = [n for n in nodes if n.get("light")]
                c_nodes = [n for n in nodes if n.get("camera")]
                l_n = len(l_nodes)
                c_n = len(c_nodes)
                light_count += l_n
                camera_count += c_n
                for n in l_nodes:
                    light_names.append(n.get("name") or "Light")
                for n in c_nodes:
                    light_names.append(n.get("name") or "Camera")
                parts = ["%d nodes" % len(nodes)]
                if l_n:
                    parts.append("%d lights" % l_n)
                if c_n:
                    parts.append("%d cams" % c_n)
                row = (guid, e.unity_path, " · ".join(parts))
                if e.kind == "scene":
                    scenes.append(row)
                else:
                    prefabs.append(row)
            elif e.kind == "model":
                models.append((guid, e.unity_path, e.ext.lstrip(".").upper()))
            elif e.kind == "material":
                mat_count += 1
                md = ua.parse_material(e.asset)
                mname = md["name"] if md else os.path.splitext(e.basename)[0]
                icon_id = 0
                if md:
                    s_guid = md.get("shader_guid")
                    s_ent = entries.get(s_guid) if s_guid else None
                    s_name = "Standard" if s_guid == ua.STANDARD_SHADER_GUID else (
                        ua.shader_name_from_file(s_ent.asset) if s_ent and s_ent.kind == "shader" else None
                    )
                    tkey = sm.preview_tex_key(md, shader_name=s_name)
                    tinfo = md.get("tex", {}).get(tkey) if tkey else None
                    tex_ent = entries.get(tinfo["guid"]) if tinfo and tinfo.get("guid") else None
                    if tex_ent and tex_ent.kind == "image":
                        icon_id = _load_icon("mat", guid, tex_ent.asset, tex_ent.ext)
                mat_rows.append((guid, mname, e.unity_path, icon_id))
                mat_enum.append((guid, mname, e.unity_path, icon_id, len(mat_enum)))
            elif e.kind in ("image", "psd"):
                tex_count += 1
                tname = os.path.splitext(e.basename)[0]
                icon_id = _load_icon("tex", guid, e.asset, e.ext) if e.kind == "image" else 0
                tex_rows.append((guid, tname, e.unity_path, icon_id))
                tex_enum.append((guid, tname, e.unity_path, icon_id, len(tex_enum)))
            elif e.kind == "anim":
                anim_count += 1
                clip = ua.parse_anim(e.asset)
                anim_names.append((clip["name"] if clip and clip.get("name") else os.path.splitext(e.basename)[0]))
            elif e.kind == "audio":
                audio_count += 1
    finally:
        shutil.rmtree(temp, ignore_errors=True)
        # NOTE: thumb_dir is intentionally NOT removed here.  Blender loads
        # preview icons lazily when the popup actually draws them, so the
        # files must stay on disk until _reset_preview_cache() runs (when the
        # dialog closes / unregisters).  See _reset_preview_cache().

    _MAT_ENUM_ITEMS = mat_enum
    _TEX_ENUM_ITEMS = tex_enum
    return {
        "package_name": os.path.basename(fp),
        "scenes": scenes,
        "prefabs": prefabs,
        "models": models,
        "materials": mat_rows,
        "textures": tex_rows,
        "lights": light_names,
        "anims": anim_names,
        "mat_count": mat_count,
        "tex_count": tex_count,
        "anim_count": anim_count,
        "audio_count": audio_count,
        "light_count": light_count,
        "camera_count": camera_count,
        "mat_picker_touched": False,
    }


# ============================================================ preferences & shared defaults
class UPKG_ImportDefaults(bpy.types.PropertyGroup):
    import_models: BoolProperty(name="Models (.fbx .obj .dae .gltf)", default=True)
    convert_materials: BoolProperty(name="Convert .mat to Blender materials", default=True)
    import_prefabs: BoolProperty(name="Prefabs (hierarchy, best effort)", default=True)
    import_scenes: BoolProperty(name="Scenes (.unity, can be huge)", default=False)
    import_animations: BoolProperty(name="Animations (.anim)", default=True)
    export_audio: BoolProperty(name="Export audio", default=True)
    export_other: BoolProperty(name="Export every other file as-is", default=True,
                               description="Shaders, scripts, controllers, raw .mat/.prefab/.anim copies")
    use_collections: BoolProperty(name="Organize into collections", default=True)
    skip_existing: BoolProperty(name="Skip already imported assets", default=True)
    name_match_materials: BoolProperty(
        name="Match materials by name", default=True,
        description="When a model has no explicit Unity material link, use the .mat with the same name")
    choose_folders: BoolProperty(name="Choose folders before importing", default=False)
    path_filter: StringProperty(
        name="Path filter", default="",
        description="Only import files whose Unity path contains one of these words (separate with ;)")

    automatic_bone_orientation: BoolProperty(name="Automatic bone orientation", default=True)
    ignore_leaf_bones: BoolProperty(name="Ignore leaf bones", default=False)
    fbx_use_anim: BoolProperty(name="Import FBX animation", default=True)
    global_scale: FloatProperty(name="Scale", default=1.0, min=0.0001, max=1000.0)

    # Categorized dropdown foldout states (Stage 1)
    show_model_section: BoolProperty(name="Model", default=True)
    show_materials_section: BoolProperty(name="Materials", default=False)
    show_textures_section: BoolProperty(name="Textures & Extras", default=False)

    # Stage 2 dropdown states
    show_material_thumbs: BoolProperty(name="Material Gallery", default=False)
    show_texture_thumbs: BoolProperty(name="Texture Gallery", default=False)
    show_lights_list: BoolProperty(name="Lights & Cameras List", default=False)
    show_anims_list: BoolProperty(name="Animations List", default=False)


class UnitypackageAddonPreferences(bpy.types.AddonPreferences):
    bl_idname = __package__

    export_dir: StringProperty(
        name="Export Folder",
        description="Textures, audio, models and other files from the package are written here, "
                    "keeping the original Unity folder structure",
        subtype='DIR_PATH',
        default="",
    ) # type: ignore

    drop_what_to_import_dialog: BoolProperty(
        name="Show 'What to import' dialog on drag & drop",
        description="When off, dragging a .unitypackage into the viewport starts importing immediately. "
                    "When on, categorized options and an asset picker dialog appear first",
        default=False,
    ) # type: ignore

    drop_asset_picker: BoolProperty(
        name="Show Scenes / Prefabs / Models picker step",
        description="When enabled with the drag & drop dialog, opens a second tab view to pick specific "
                    "Scenes, Prefabs, or Models before starting the import",
        default=True,
    ) # type: ignore

    picker_load_thumbnails: BoolProperty(
        name="Load material & texture thumbnails in picker",
        description="When enabled, loads preview thumbnails for materials and textures in the picker dropdowns. "
                    "Disable for faster opening on large or low-end setups",
        default=True,
    ) # type: ignore

    picker_detailed_stats: BoolProperty(
        name="Show detailed package counts in picker",
        description="When enabled, displays extra breakdown counts (animations, audio) in the picker summary",
        default=True,
    ) # type: ignore

    auto_link_materials: BoolProperty(
        name="Auto-link materials and textures",
        description="After each model is imported, find its Unity materials and textures in the package "
                    "(even outside the selected folders), repair texture paths so nothing is magenta, and "
                    "write a report of anything that could not be found. Turn off to get the old behaviour",
        default=True,
    ) # type: ignore
    cleanup_orphans: BoolProperty(
        name="Remove unused placeholder materials/images",
        description="Delete the empty placeholder materials and missing-file images that the model importer "
                    "creates once they have been replaced, and drop the .001 suffix from the real ones. "
                    "Only data created by the import is ever removed",
        default=True,
    ) # type: ignore

    mat_search_parents: BoolProperty(
        name="Search parent folders for textures",
        description="When importing a loose .mat, also look in the folders above it (up to the Unity Assets "
                    "folder) for its textures. Turn off to only search the .mat's own folder",
        default=True,
    ) # type: ignore
    mat_search_limit: IntProperty(
        name="Max files to inspect",
        description="Safety limit for the texture search of a loose .mat import (number of .meta files read). "
                    "Lower it on slow disks",
        default=40000, min=1000, max=1000000,
    ) # type: ignore

    def draw(self, context):
        lay = self.layout
        lay.prop(self, "export_dir")
        lay.label(text="No custom output directory, files will be sent to C:/Users/(pc)/unity_assets_exported instead!")
        box = lay.box()
        box.label(text="Drag & drop")
        box.prop(self, "drop_what_to_import_dialog")
        row = box.row()
        row.enabled = self.drop_what_to_import_dialog
        row.prop(self, "drop_asset_picker")
        row2 = box.row()
        row2.enabled = self.drop_what_to_import_dialog and self.drop_asset_picker
        row2.prop(self, "picker_load_thumbnails")
        row3 = box.row()
        row3.enabled = self.drop_what_to_import_dialog and self.drop_asset_picker
        row3.prop(self, "picker_detailed_stats")
        box = lay.box()
        box.label(text="Materials and textures")
        box.prop(self, "auto_link_materials")
        row = box.row()
        row.enabled = self.auto_link_materials
        row.prop(self, "cleanup_orphans")
        box = lay.box()
        box.label(text="(Experimental) Loose .mat import (select an object, drag a .mat into the viewport)")
        box.prop(self, "mat_search_parents")
        box.prop(self, "mat_search_limit")


# ============================================================ the job
class Job:
    """One import run (one or more .unitypackage files). Driven by _tick through a generator."""

    def __init__(self, filepaths, opts, export_root, scene=None, selected_guids=None):
        self.filepaths = filepaths
        self.o = opts
        self.export_root = export_root
        self.scene = scene or bpy.context.scene
        self.selected_guids = set(selected_guids) if selected_guids is not None else None
        self.gen = self._run()
        self.waiting = False
        self.request_dialog = False
        self.cancelled = False
        self.flush = False
        self.groups = []
        self.selected_dirs = None
        self.pkg_idx = 0
        self.temp = None
        self.logs = []
        self.stat = dict(models=0, materials=0, images=0, prefabs=0, anims=0, raw=0, errors=0)
        self.images, self.mats, self.mats_by_name = {}, {}, {}
        self.model_objs, self.all_objs = {}, []
        self.shader_cache = {}
        self.psd = set()
        self.existing_models = set()
        self.auto = bool(opts.get("auto_link"))
        self.cleanup = self.auto and bool(opts.get("cleanup_orphans", True))
        self.bad = set()
        self.problems = {}
        self.mat_ents = {}
        self.tex_by_name = {}
        self.tex_by_stem = {}
        self.file_ok = {}
        self.cur_mat = ""
        self.problem_total = 0
        self.fresh_mats, self.fresh_imgs = set(), set()
        if opts["skip_existing"]:
            for im in bpy.data.images:
                if "upkg_guid" in im:
                    self.images.setdefault(im["upkg_guid"], im)
            for m in bpy.data.materials:
                if "upkg_guid" in m:
                    self.mats.setdefault(m["upkg_guid"], m)
                    self.mats_by_name.setdefault(build.base_name(m.name), m)
            self.existing_models = {ob["upkg_guid"] for ob in bpy.data.objects if "upkg_guid" in ob}

    def log(self, msg):
        print("[UPKGBlend]", msg)
        self.logs.append(msg)

    def set(self, frac, text):
        n = len(self.filepaths)
        overall = (self.pkg_idx + frac) / n
        prefix = "Importing %d/%d - " % (self.pkg_idx + 1, n) if n > 1 else "Importing - "
        progress.update(overall, prefix + text)

    def _target_scene(self):
        try:
            if self.scene is not None and self.scene.name in bpy.data.scenes:
                return self.scene
        except ReferenceError:
            pass
        self.scene = bpy.context.scene or (bpy.data.scenes[0] if bpy.data.scenes else None)
        return self.scene

    def _mirror(self, e):
        dest = package.safe_join(self.out_dir, e.unity_path)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        if not os.path.isfile(dest) or os.path.getsize(dest) != e.size:
            shutil.copy2(e.asset, dest)
        return dest

    def _coll(self, e):
        sc = self._target_scene()
        base_coll = sc.collection if sc is not None else bpy.data.collections.new("UPKGBlend")
        if not self.o["use_collections"]:
            return base_coll
        root = self.root if getattr(self, "root", None) is not None else base_coll
        leaf = posixpath.basename(e.dirname) or "Assets"
        c = self.colls.get(leaf)
        if c is None:
            c = bpy.data.collections.new(leaf)
            root.children.link(c)
            self.colls[leaf] = c
        return c

    @staticmethod
    def _move(objs, coll):
        for ob in objs:
            for c in list(ob.users_collection):
                c.objects.unlink(ob)
            coll.objects.link(ob)

    def _shader_name(self, guid):
        if not guid:
            return None
        if guid == ua.STANDARD_SHADER_GUID:
            return "Standard"
        if guid not in self.shader_cache:
            ent = self.entries.get(guid)
            self.shader_cache[guid] = ua.shader_name_from_file(ent.asset) if ent and ent.kind == "shader" else None
        return self.shader_cache[guid]

    def _passes_selection(self, e, pf):
        if not package.passes(e, pf, self.selected_dirs):
            return False
        if self.selected_guids is not None and e.kind in ("scene", "prefab", "model", "material", "image", "psd"):
            return e.guid in self.selected_guids
        return True

    def _run(self):
        for idx, fp in enumerate(self.filepaths):
            self.pkg_idx = idx
            yield from self._run_package(fp)
            self._cleanup_temp()
            if self.cancelled:
                return

    def _run_package(self, fp):
        o = self.o
        pkg_name = os.path.splitext(os.path.basename(fp))[0]
        self.out_dir = os.path.join(self.export_root, pkg_name)
        os.makedirs(self.out_dir, exist_ok=True)
        self.status = {}

        self.temp = tempfile.mkdtemp(prefix="unitypackage_")
        self.set(0.0, "Extracting")
        yield
        for frac in package.extract_iter(fp, self.temp):
            self.set(0.15 * frac, "Extracting %d%%" % int(frac * 100))
            yield
        entries = self.entries = package.scan(self.temp)
        if not entries:
            self.log("%s: no assets found" % pkg_name)
            return
        if self.auto:
            self._index_entries()

        pf = [p.strip().lower() for p in o["path_filter"].split(";") if p.strip()]
        self.selected_dirs = None
        if o["choose_folders"]:
            cand = [e for e in entries.values() if package.passes(e, pf, None)]
            self.groups = package.group_folders(cand)
            self.waiting = self.request_dialog = True
            self.set(0.15, "Waiting for folder selection")
            yield
            while self.waiting:
                yield
            if self.cancelled:
                return
        chosen = [e for e in entries.values() if self._passes_selection(e, pf)]
        by_kind = {}
        for e in chosen:
            by_kind.setdefault(e.kind, []).append(e)

        work = [("image", e, 1.0) for e in by_kind.get("image", [])]
        work += [("raw", e, 0.3) for e in by_kind.get("psd", [])]
        if o["export_audio"]:
            work += [("raw", e, 0.3) for e in by_kind.get("audio", [])]
        if o["convert_materials"]:
            work += [("material", e, 1.0) for e in by_kind.get("material", [])]
        if o["import_models"]:
            work += [("model", e, 2.0 + e.size / 1e6 * 3.0) for e in by_kind.get("model", [])]
        if o["import_prefabs"]:
            work += [("prefab", e, 1.5) for e in by_kind.get("prefab", [])]
        if o["import_scenes"]:
            work += [("prefab", e, 3.0) for e in by_kind.get("scene", [])]
        if o["import_animations"]:
            work += [("anim", e, 1.0) for e in by_kind.get("anim", [])]
        if o["export_other"]:
            done_kinds = {"image", "psd", "audio", "material", "model", "prefab", "scene", "anim"}
            for kind, lst in by_kind.items():
                if kind not in done_kinds:
                    work += [("raw", e, 0.2) for e in lst]
        total = sum(w for _, _, w in work) or 1.0

        sc = self._target_scene()
        if o["use_collections"] and sc is not None:
            self.root = bpy.data.collections.new(pkg_name)
            sc.collection.children.link(self.root)
        else:
            self.root = None
        self.colls = {}

        done = 0.0
        for i, (kind, e, w) in enumerate(work):
            if self.cancelled:
                return
            self.set(0.15 + 0.85 * done / total, "%s (%d/%d)" % (e.basename, i + 1, len(work)))
            self.flush = True
            yield
            try:
                getattr(self, "_h_" + kind)(e)
                self.status.setdefault(e.guid, "ok")
            except Exception as ex:
                traceback.print_exc()
                self.stat["errors"] += 1
                self.status[e.guid] = "error"
                self.log("%s: %s" % (e.unity_path, ex))
            done += w
            yield

        if self.cleanup:
            self._remove_orphans()
        self._write_reports(pkg_name, entries)

    def _h_raw(self, e):
        if e.kind == "psd":
            self._store_psd(e)
            return
        self._mirror(e)
        self.stat["raw"] += 1

    def _store_psd(self, e):
        if e.guid in self.psd:
            return
        self._mirror(e)
        self.psd.add(e.guid)
        self.stat["raw"] += 1

    def _h_image(self, e):
        if e.guid in self.images:
            return
        dest = self._mirror(e)
        img = bpy.data.images.load(dest, check_existing=True)
        img["upkg_guid"] = e.guid
        self.images[e.guid] = img
        self.fresh_imgs.add(e.guid)
        self.stat["images"] += 1

    def _h_material(self, e):
        if self.o["export_other"]:
            self._mirror(e)
        if e.guid in self.mats or e.guid in self.bad:
            return
        md = ua.parse_material(e.asset)
        if md is None:
            self.log("%s: binary-serialized material, copied as-is (set Unity to Force Text)" % e.unity_path)
            self._mirror(e)
            self.status[e.guid] = "unsupported"
            self.bad.add(e.guid)
            return
        self.cur_mat = md["name"]
        mat = build.build_material(md, self._image_for, self._shader_name(md["shader_guid"]))
        mat["upkg_guid"] = e.guid
        mat["upkg_path"] = e.unity_path
        self.mats[e.guid] = mat
        self.fresh_mats.add(e.guid)
        self.mats_by_name.setdefault(md["name"], mat)
        self.stat["materials"] += 1

    def _h_model(self, e):
        if e.guid in self.existing_models:
            self.model_objs[e.guid] = [ob for ob in bpy.data.objects if ob.get("upkg_guid") == e.guid]
            self.status[e.guid] = "skipped (already imported)"
            return
        o = self.o
        dest = self._mirror(e)
        before = {ob.name for ob in bpy.data.objects}
        before_imgs = set(bpy.data.images.keys()) if self.auto else None
        for ob in bpy.context.view_layer.objects:
            ob.select_set(False)
        if e.ext == ".fbx":
            bpy.ops.import_scene.fbx(
                filepath=dest,
                automatic_bone_orientation=o["automatic_bone_orientation"],
                use_custom_normals=True,
                use_image_search=not self.auto,
                use_anim=o["fbx_use_anim"],
                global_scale=o["global_scale"],
                use_prepost_rot=True,
                ignore_leaf_bones=o["ignore_leaf_bones"],
            )
        elif e.ext == ".obj":
            bpy.ops.wm.obj_import(filepath=dest)
        elif e.ext == ".dae":
            bpy.ops.wm.collada_import(filepath=dest)
        elif e.ext in (".gltf", ".glb"):
            bpy.ops.import_scene.gltf(filepath=dest)
        new = [ob for ob in bpy.data.objects if ob.name not in before]
        for ob in new:
            ob["upkg_guid"] = e.guid
            ob["upkg_path"] = e.unity_path
        self._move(new, self._coll(e))
        self.model_objs[e.guid] = new
        self.all_objs.extend(new)

        if self.auto:
            self._tag_import_data(new, before_imgs)
        name_map = {}
        if e.meta:
            wanted = self._slot_names(new) if self.auto else None
            for name, mguid in ua.parse_model_meta(e.meta).items():
                if wanted is not None:
                    if name not in wanted:
                        continue
                    mat = self._material_for(mguid)
                else:
                    mat = self.mats.get(mguid)
                if mat is not None:
                    name_map[name] = mat
        if o["name_match_materials"] and not self.auto:
            for name, m in self.mats_by_name.items():
                name_map.setdefault(name, m)
        if name_map:
            build.remap_materials(new, name_map)
        if self.auto:
            self._auto_link(e, new)
        self.stat["models"] += 1

    def _h_prefab(self, e):
        data = ua.parse_prefab(e.asset)
        if data is None:
            self.log("%s: binary-serialized, skipped" % e.unity_path)
            self.status[e.guid] = "unsupported"
            return
        if not data["nodes"]:
            self.log("%s: prefab variant of %d other prefab(s) - nothing to rebuild" % (e.unity_path, len(data["variants"])))
            self.status[e.guid] = "unsupported"
            return
        if self.auto and self.o["convert_materials"]:
            for node in data["nodes"]:
                for mg in node["materials"]:
                    if mg:
                        self._material_for(mg)
        name = os.path.splitext(e.basename)[0]
        coll = bpy.data.collections.new("Prefab " + name)
        sc = self._target_scene()
        parent_coll = self.root if (self.o["use_collections"] and self.root is not None) else (sc.collection if sc else None)
        if parent_coll is not None:
            parent_coll.children.link(coll)
        build.build_prefab(name, data, self.model_objs, self.mats, coll, self.log)
        self.stat["prefabs"] += 1

    def _h_anim(self, e):
        clip = ua.parse_anim(e.asset)
        if clip is None:
            self.status[e.guid] = "unsupported"
            return
        build.build_clip(clip, self.all_objs, self.log)
        self.stat["anims"] += 1

    def _index_entries(self):
        self.mat_ents, self.tex_by_name, self.tex_by_stem = {}, {}, {}
        self.bad.clear()
        self.problems = {}
        for e in self.entries.values():
            if e.kind == "material":
                key = build.norm_name(posixpath.splitext(e.basename)[0])
                self.mat_ents.setdefault(key, []).append(e)
            elif e.kind in ("image", "psd"):
                low = e.basename.lower()
                self.tex_by_name.setdefault(low, []).append(e)
                self.tex_by_stem.setdefault(posixpath.splitext(low)[0], []).append(e)
        for table in (self.mat_ents, self.tex_by_name, self.tex_by_stem):
            for lst in table.values():
                lst.sort(key=lambda en: en.unity_path)

    @staticmethod
    def _closest(cands, ref_dir):
        if len(cands) == 1:
            return cands[0]
        ref = ref_dir.split("/") if ref_dir else []

        def score(en):
            d = en.dirname.split("/") if en.dirname else []
            n = 0
            for a, b in zip(ref, d):
                if a != b:
                    break
                n += 1
            return (n, -len(d))
        return max(cands, key=score)

    @staticmethod
    def _slot_names(objs):
        names = set()
        for ob in objs:
            if ob.type == 'MESH':
                for slot in ob.material_slots:
                    if slot.material is not None:
                        names.add(slot.material.name)
                        names.add(build.base_name(slot.material.name))
        return names

    def _problem(self, reason, what):
        self.problems.setdefault((reason, what), set()).add(self.cur_mat or "?")

    def _image_for(self, guid):
        img = self.images.get(guid)
        if img is not None or not self.auto or guid in self.bad:
            return img
        e = self.entries.get(guid)
        if e is None:
            self.bad.add(guid)
            self._problem("texture is not in this package (probably in another .unitypackage)", guid)
            return None
        if e.kind == "psd":
            self.bad.add(guid)
            try:
                self._store_psd(e)
                self.status[guid] = "stored in the export folder (Photoshop file, not converted)"
            except OSError as ex:
                self._problem("Photoshop file could not be copied (%s)" % ex, e.unity_path)
                return None
            self._problem("Photoshop file kept as .psd in the export folder (Blender cannot display it)", e.unity_path)
            return None
        if e.kind != "image":
            self.bad.add(guid)
            self._problem("Blender cannot read this texture format (%s)" % (e.ext or "?"), e.unity_path)
            return None
        try:
            self._h_image(e)
            self.status.setdefault(guid, "ok (loaded because a material needs it)")
        except Exception as ex:
            self.bad.add(guid)
            self._problem("texture failed to load (%s)" % ex, e.unity_path)
        return self.images.get(guid)

    def _material_for(self, guid):
        mat = self.mats.get(guid)
        if mat is not None:
            return mat
        if not (self.auto and self.o["convert_materials"]) or guid in self.bad:
            return None
        e = self.entries.get(guid)
        if e is None or e.kind != "material":
            self.bad.add(guid)
            return None
        keep = self.cur_mat
        try:
            self._h_material(e)
            self.status.setdefault(guid, "ok (built because a model needs it)")
        except Exception as ex:
            traceback.print_exc()
            self.stat["errors"] += 1
            self.log("%s: %s" % (e.unity_path, ex))
        finally:
            self.cur_mat = keep
        if guid not in self.mats:
            self.bad.add(guid)
        return self.mats.get(guid)

    def _tag_import_data(self, new_objs, before_imgs):
        for name in set(bpy.data.images.keys()) - before_imgs:
            bpy.data.images[name]["upkg_fbx"] = 1
        for ob in new_objs:
            if ob.type == 'MESH':
                for slot in ob.material_slots:
                    m = slot.material
                    if m is not None and "upkg_guid" not in m:
                        m["upkg_fbx"] = 1

    def _auto_link(self, e, new_objs):
        ref = e.dirname
        resolved, replaced = {}, []
        for ob in new_objs:
            if ob.type != 'MESH':
                continue
            for slot in ob.material_slots:
                old = slot.material
                if old is None or "upkg_guid" in old:
                    continue
                if old.name not in resolved:
                    resolved[old.name] = self._match_material(old, ref)
                    if resolved[old.name] is None:
                        self.cur_mat = old.name
                        self._repair_textures(old, ref)
                new = resolved[old.name]
                if new is not None:
                    slot.material = new
                    replaced.append(old)
        for old in replaced:
            try:
                if old.users == 0:
                    bpy.data.materials.remove(old)
            except ReferenceError:
                pass

    def _match_material(self, mat, ref_dir):
        if not (self.o["convert_materials"] and self.o["name_match_materials"]):
            return None
        ents = self.mat_ents.get(build.norm_name(mat.name))
        if not ents:
            return None
        return self._material_for(self._closest(ents, ref_dir).guid)

    def _repair_textures(self, mat, ref_dir):
        nt = mat.node_tree if mat.use_nodes else None
        if nt is None:
            return
        for node in nt.nodes:
            if node.type != 'TEX_IMAGE' or node.image is None:
                continue
            im = node.image
            if im.source != 'FILE' or im.packed_file:
                continue
            fp = im.filepath
            ok = self.file_ok.get(fp)
            if ok is None:
                ok = self.file_ok[fp] = os.path.isfile(bpy.path.abspath(fp))
            if ok:
                continue
            base = re.split(r"[\\/]", fp)[-1].lower()
            pick = self._pick_texture(base, ref_dir)
            if pick is None:
                self._problem("texture used by the model was not found in this package", base or "(empty path)")
                continue
            new = self._image_for(pick.guid)
            if new is None:
                continue
            if im.colorspace_settings.name == "Non-Color":
                new.colorspace_settings.name = "Non-Color"
            node.image = new

    def _pick_texture(self, base, ref_dir):
        stem = posixpath.splitext(base)[0]
        for table, key in ((self.tex_by_name, base), (self.tex_by_stem, stem)):
            readable = [c for c in table.get(key, ()) if c.kind == "image"]
            if readable:
                return self._closest(readable, ref_dir)
        lst = self.tex_by_name.get(base) or self.tex_by_stem.get(stem)
        return self._closest(lst, ref_dir) if lst else None

    def _remove_orphans(self):
        for m in list(bpy.data.materials):
            if m.users == 0 and "upkg_fbx" in m and "upkg_guid" not in m:
                bpy.data.materials.remove(m)
        for im in list(bpy.data.images):
            if im.users == 0 and "upkg_fbx" in im and "upkg_guid" not in im:
                bpy.data.images.remove(im)
        for guids, table, store in ((self.fresh_mats, self.mats, bpy.data.materials),
                                    (self.fresh_imgs, self.images, bpy.data.images)):
            for g in guids:
                idb = table.get(g)
                try:
                    clean = build.base_name(idb.name) if idb is not None else None
                    if clean and clean != idb.name and clean not in store:
                        idb.name = clean
                except ReferenceError:
                    pass
        self.fresh_mats.clear()
        self.fresh_imgs.clear()

    def _write_reports(self, pkg_name, entries):
        try:
            manifest = {g: {"path": e.unity_path, "kind": e.kind, "status": self.status.get(g, "not selected")}
                        for g, e in entries.items()}
            with open(os.path.join(self.out_dir, "import_manifest.json"), "w", encoding="utf-8") as f:
                json.dump(manifest, f, indent=1)
            lines = list(self.logs)
            if self.problems:
                lines += ["", "==== Textures that could not be linked (%d) ====" % len(self.problems)]
                for (reason, what), mats in sorted(self.problems.items()):
                    lines.append("%s: %s   [used by: %s]" % (reason, what, ", ".join(sorted(mats)[:6])))
            with open(os.path.join(self.out_dir, "import_log.txt"), "w", encoding="utf-8") as f:
                f.write("\n".join(lines))
            self.problem_total += len(self.problems)
        except OSError as ex:
            print("[UPKGBlend] could not write reports:", ex)

    def _cleanup_temp(self):
        if self.temp:
            shutil.rmtree(self.temp, ignore_errors=True)
            self.temp = None

    def finish(self, error=False):
        self._cleanup_temp()
        try:
            progress.end()
        except Exception:
            traceback.print_exc()
        s = self.stat
        if self.cancelled:
            msg = "UPKGBlend: import cancelled"
        elif error:
            msg = "UPKGBlend: import failed, see the system console"
        else:
            msg = ("UPKGBlend: imported %d models, %d materials, %d textures, %d prefabs, %d clips (%d errors)"
                   % (s["models"], s["materials"], s["images"], s["prefabs"], s["anims"], s["errors"]))
            if self.psd:
                msg += ", %d .psd saved to the export folder" % len(self.psd)
            if self.problem_total:
                msg += " - %d textures could not be linked, see import_log.txt" % self.problem_total
        print(msg)
        _status_text(msg)


def _status_text(msg):
    try:
        for win in bpy.context.window_manager.windows:
            win.workspace.status_text_set(msg)

        def clear():
            for win in bpy.context.window_manager.windows:
                win.workspace.status_text_set(None)
            return None
        bpy.app.timers.register(clear, first_interval=10.0)
    except Exception:
        pass


# ============================================================ timer driver
def _tick():
    global _JOB
    job = _JOB
    if job is None:
        progress.state["active"] = False
        return None
    if progress.state["cancel"]:
        job.cancelled = True
    if job.cancelled:
        try:
            job.finish()
        finally:
            _JOB = None
        return None
    t0 = time.perf_counter()
    try:
        while True:
            next(job.gen)
            if job.request_dialog:
                job.request_dialog = False
                _open_dialog()
                break
            if job.flush:
                job.flush = False
                break
            if job.waiting or time.perf_counter() - t0 > 0.05:
                break
    except StopIteration:
        try:
            job.finish()
        finally:
            _JOB = None
        return None
    except Exception:
        traceback.print_exc()
        try:
            job.finish(error=True)
        finally:
            _JOB = None
        return None
    progress.redraw()
    return 0.2 if job.waiting else 0.01


def _open_dialog():
    try:
        wm = bpy.context.window_manager
        with bpy.context.temp_override(window=wm.windows[0]):
            bpy.ops.upkg.select_contents('INVOKE_DEFAULT')
    except Exception:
        traceback.print_exc()
        if _JOB:
            _JOB.selected_dirs = None
            _JOB.waiting = False


# ============================================================ folder picker
class UPKG_FolderItem(bpy.types.PropertyGroup):
    path: StringProperty()
    count: bpy.props.IntProperty()
    selected: BoolProperty(default=True)


class UPKG_OT_select_contents(bpy.types.Operator):
    bl_idname = "upkg.select_contents"
    bl_label = "UPKGBlend - Choose folders to import"

    items: CollectionProperty(type=UPKG_FolderItem)

    def invoke(self, context, event):
        if _JOB is None:
            return {'CANCELLED'}
        self.items.clear()
        for path, count in _JOB.groups:
            it = self.items.add()
            it.path, it.count, it.selected = path or "(package root)", count, True
        return context.window_manager.invoke_props_dialog(self, width=560)

    def draw(self, context):
        col = self.layout.column(align=True)
        col.label(text="Tick the folders you want to import:")
        for it in self.items:
            col.prop(it, "selected", text="%s   (%d files)" % (it.path, it.count))

    def execute(self, context):
        if _JOB is not None:
            _JOB.selected_dirs = {("" if it.path == "(package root)" else it.path)
                                  for it in self.items if it.selected}
            _JOB.waiting = False
        return {'FINISHED'}

    def cancel(self, context):
        if _JOB is not None:
            _JOB.cancelled = True
            _JOB.waiting = False


# ============================================================ Stage 2: Asset Picker Popup
class UPKG_AssetChoice(bpy.types.PropertyGroup):
    guid: StringProperty()
    kind: StringProperty()
    path: StringProperty()
    meta_info: StringProperty()
    selected: BoolProperty(default=True)


class UPKG_GalleryChoice(bpy.types.PropertyGroup):
    guid: StringProperty()
    name: StringProperty()
    path: StringProperty()
    icon_id: IntProperty(default=0)
    selected: BoolProperty(default=False)


class UPKG_OT_asset_picker_bulk(bpy.types.Operator):
    bl_idname = "upkg.asset_picker_bulk"
    bl_label = "Select Bulk"
    bl_options = {'INTERNAL'}

    select_all: BoolProperty(default=True)

    def execute(self, context):
        op = getattr(context, "active_operator", None)
        if op is not None and hasattr(op, "assets"):
            cur_tab = getattr(op, "tab", "SCENES")
            for item in op.assets:
                if item.kind == cur_tab:
                    item.selected = self.select_all
        return {'FINISHED'}


class UPKG_OT_gallery_toggle_active(bpy.types.Operator):
    bl_idname = "upkg.gallery_toggle_active"
    bl_label = "Toggle Selected"
    bl_options = {'INTERNAL'}

    mode: StringProperty(default="MAT")

    def execute(self, context):
        op = getattr(context, "active_operator", None)
        if op is None:
            return {'CANCELLED'}
        if self.mode == "MAT":
            _PICKER_STATE["mat_picker_touched"] = True
            guid = getattr(op, "mat_gallery", "")
            for it in op.materials:
                if it.guid == guid:
                    it.selected = not it.selected
                    break
        else:
            guid = getattr(op, "tex_gallery", "")
            for it in op.textures:
                if it.guid == guid:
                    it.selected = not it.selected
                    break
        return {'FINISHED'}


class UPKG_OT_drop_asset_picker(bpy.types.Operator):
    bl_idname = "upkg.drop_asset_picker"
    bl_label = "Import from Unitypackage"
    bl_options = {'INTERNAL'}

    tab: EnumProperty(
        name="Category",
        items=(
            ('SCENES', "Scenes", "Select scenes to import"),
            ('PREFABS', "Prefabs", "Select prefabs to import"),
            ('MODELS', "Models", "Select models to import"),
        ),
        default='SCENES',
    )
    assets: CollectionProperty(type=UPKG_AssetChoice)
    materials: CollectionProperty(type=UPKG_GalleryChoice)
    textures: CollectionProperty(type=UPKG_GalleryChoice)
    mat_gallery: EnumProperty(
        name="Material Gallery",
        items=_mat_enum_items,
        update=_on_mat_gallery_select,
    )
    tex_gallery: EnumProperty(
        name="Texture Gallery",
        items=_tex_enum_items,
    )

    def invoke(self, context, event):
        global _PICKER_STATE
        self.assets.clear()
        self.materials.clear()
        self.textures.clear()
        chosen_default = None
        for kind_key, kind_tag, prop_name in (
            ("scenes", "SCENES", "import_scenes"),
            ("prefabs", "PREFABS", "import_prefabs"),
            ("models", "MODELS", "import_models"),
        ):
            rows = _PICKER_STATE.get(kind_key, [])
            is_on = bool(getattr(context.window_manager.upkg_import_defaults, prop_name, True))
            if rows and chosen_default is None:
                chosen_default = kind_tag
            for guid, path, info in rows:
                it = self.assets.add()
                it.guid = guid
                it.kind = kind_tag
                it.path = path
                it.meta_info = info
                it.selected = is_on
        for guid, mname, mpath, icon_id in _PICKER_STATE.get("materials", []):
            mit = self.materials.add()
            mit.guid = guid
            mit.name = mname
            mit.path = mpath
            mit.icon_id = icon_id
            mit.selected = False
        for guid, tname, tpath, icon_id in _PICKER_STATE.get("textures", []):
            tit = self.textures.add()
            tit.guid = guid
            tit.name = tname
            tit.path = tpath
            tit.icon_id = icon_id
            tit.selected = False
        self.tab = chosen_default or 'SCENES'
        return context.window_manager.invoke_props_dialog(self, width=560)

    def _draw_gallery(self, layout, prefs, items, gallery_prop, mode):
        box = layout.box()
        if not items:
            box.label(text="No items found in package")
            return
        grid = box.grid_flow(row_major=True, columns=3, even_columns=True, even_rows=False, align=True)
        for it in items:
            row = grid.row(align=True)
            if prefs.picker_load_thumbnails and it.icon_id:
                row.label(text="", icon_value=it.icon_id)
            else:
                row.label(text="", icon='MATERIAL' if mode == "MAT" else 'TEXTURE')
            row.prop(it, "selected", text=it.name)
        ctrl = box.row(align=True)
        ctrl.prop(self, gallery_prop, text="")
        op_tog = ctrl.operator("upkg.gallery_toggle_active", text="Toggle Picked")
        op_tog.mode = mode

    def draw(self, context):
        lay = self.layout
        prefs = context.preferences.addons[__package__].preferences
        defs = context.window_manager.upkg_import_defaults
        lay.label(text=_PICKER_STATE.get("package_name", ""), icon='FILE_ARCHIVE')

        row = lay.row(align=True)
        for tag, label, icon in (
            ('SCENES', "Scenes (%d)" % len(_PICKER_STATE.get("scenes", [])), 'SCENE_DATA'),
            ('PREFABS', "Prefabs (%d)" % len(_PICKER_STATE.get("prefabs", [])), 'OUTLINER_OB_GROUP_INSTANCE'),
            ('MODELS', "Models (%d)" % len(_PICKER_STATE.get("models", [])), 'MESH_DATA'),
        ):
            row.prop_enum(self, "tab", tag, text=label, icon=icon)

        box = lay.box()
        matching = [it for it in self.assets if it.kind == self.tab]
        if not matching:
            box.label(text="No items in this category")
        else:
            for it in matching:
                r = box.row(align=True)
                r.prop(it, "selected", text=it.path)
                if it.meta_info:
                    r.label(text=it.meta_info)

        bulk = lay.row(align=True)
        op_all = bulk.operator("upkg.asset_picker_bulk", text="All")
        op_all.select_all = True
        op_none = bulk.operator("upkg.asset_picker_bulk", text="None")
        op_none.select_all = False

        # Materials dropdown + gallery
        mat_row = lay.row(align=True)
        mat_row.prop(
            defs, "show_material_thumbs",
            text="",
            icon='DOWNARROW_HLT' if defs.show_material_thumbs else 'RIGHTARROW',
            emboss=False,
        )
        mat_row.label(text="Materials: %d found in package" % _PICKER_STATE.get("mat_count", 0), icon='MATERIAL')
        if defs.show_material_thumbs:
            self._draw_gallery(lay, prefs, self.materials, "mat_gallery", "MAT")
            if _PICKER_STATE.get("mat_picker_touched") or any(mit.selected for mit in self.materials):
                warn_row = lay.row()
                warn_row.label(
                    text="Note: importing isolated materials may display missing textures.",
                    icon='ERROR',
                )

        # Textures dropdown + gallery
        tex_row = lay.row(align=True)
        tex_row.prop(
            defs, "show_texture_thumbs",
            text="",
            icon='DOWNARROW_HLT' if defs.show_texture_thumbs else 'RIGHTARROW',
            emboss=False,
        )
        tex_row.label(text="Textures: %d referenced/found" % _PICKER_STATE.get("tex_count", 0), icon='TEXTURE')
        if defs.show_texture_thumbs:
            self._draw_gallery(lay, prefs, self.textures, "tex_gallery", "TEX")

        # Lights & Cameras dropdown + name list
        light_row = lay.row(align=True)
        light_row.prop(
            defs, "show_lights_list",
            text="",
            icon='DOWNARROW_HLT' if defs.show_lights_list else 'RIGHTARROW',
            emboss=False,
        )
        light_row.label(
            text="Lights: %d · Cameras: %d in scenes/prefabs"
            % (_PICKER_STATE.get("light_count", 0), _PICKER_STATE.get("camera_count", 0)),
            icon='LIGHT',
        )
        if defs.show_lights_list:
            lbox = lay.box()
            lnames = _PICKER_STATE.get("lights", [])
            if not lnames:
                lbox.label(text="No lights or cameras found")
            else:
                for lname in lnames:
                    lbox.label(text=lname)

        # Animations dropdown + name list
        anim_row = lay.row(align=True)
        anim_row.prop(
            defs, "show_anims_list",
            text="",
            icon='DOWNARROW_HLT' if defs.show_anims_list else 'RIGHTARROW',
            emboss=False,
        )
        anim_row.label(text="Animations: %d" % _PICKER_STATE.get("anim_count", 0), icon='ACTION')
        if defs.show_anims_list:
            abox = lay.box()
            anames = _PICKER_STATE.get("anims", [])
            if not anames:
                abox.label(text="No animations found")
            else:
                for aname in anames:
                    abox.label(text=aname)

        if prefs.picker_detailed_stats:
            extra_row = lay.row()
            extra_row.label(text="Audio clips: %d" % _PICKER_STATE.get("audio_count", 0), icon='SOUND')

    def execute(self, context):
        global _PENDING_DROP, _PICKER_STATE
        paths = _PENDING_DROP
        _PENDING_DROP = None
        if not paths:
            _reset_preview_cache()
            return {'CANCELLED'}
        if _JOB is not None or progress.state["active"]:
            _reset_preview_cache()
            self.report({'ERROR'}, "An UPKGBlend import is already running")
            return {'CANCELLED'}

        picked_assets = {it.guid for it in self.assets if it.selected}
        picked_mats = {mit.guid for mit in self.materials if mit.selected}
        picked_texs = {tit.guid for tit in self.textures if tit.selected}
        picked_guids = picked_assets | picked_mats | picked_texs

        has_scene = any(it.kind == 'SCENES' and it.selected for it in self.assets)
        has_prefab = any(it.kind == 'PREFABS' and it.selected for it in self.assets)
        has_model = any(it.kind == 'MODELS' and it.selected for it in self.assets)

        defs = context.window_manager.upkg_import_defaults
        opts = {
            "import_scenes": has_scene,
            "import_prefabs": has_prefab,
            "import_models": has_model,
            "convert_materials": bool(defs.convert_materials) or bool(picked_mats),
        }
        for k, v in opts.items():
            setattr(defs, k, v)

        _PICKER_STATE["confirmed"] = True
        _start_job(context, paths, opts, selected_guids=picked_guids)
        _reset_preview_cache()
        self.report({'INFO'}, "Importing in the background >.< - Sit back, and relax!")
        return {'FINISHED'}

    def cancel(self, context):
        global _PENDING_DROP
        _PENDING_DROP = None
        _reset_preview_cache()


# ============================================================ Stage 1: Categorized 'What to import' Popup
class UPKG_OT_drop_what_to_import(bpy.types.Operator):
    bl_idname = "upkg.drop_what_to_import"
    bl_label = "What to Import"
    bl_options = {'INTERNAL'}

    global_scale: FloatProperty(name="Scale", default=1.0, min=0.0001, max=1000.0)

    import_models: BoolProperty(name="Models (.fbx .obj .dae .gltf)", default=True)
    import_prefabs: BoolProperty(name="Prefabs (hierarchy, best effort)", default=True)
    import_scenes: BoolProperty(name="Scenes (.unity, can be huge)", default=False)
    import_animations: BoolProperty(name="Animations (.anim)", default=True)
    automatic_bone_orientation: BoolProperty(name="Automatic bone orientation", default=True)
    ignore_leaf_bones: BoolProperty(name="Ignore leaf bones", default=False)
    fbx_use_anim: BoolProperty(name="Import FBX animation", default=True)

    convert_materials: BoolProperty(name="Convert .mat to Blender materials", default=True)
    name_match_materials: BoolProperty(name="Match materials by name", default=True)

    export_audio: BoolProperty(name="Export audio", default=True)
    export_other: BoolProperty(name="Export every other file as-is", default=True,
                               description="Shaders, scripts, controllers, raw .mat/.prefab/.anim copies")
    use_collections: BoolProperty(name="Organize into collections", default=True)
    skip_existing: BoolProperty(name="Skip already imported assets", default=True)

    def invoke(self, context, event):
        global _PENDING_DROP
        if not _PENDING_DROP:
            return {'CANCELLED'}
        defs = context.window_manager.upkg_import_defaults
        for n in OPT_NAMES:
            if hasattr(self, n) and hasattr(defs, n):
                setattr(self, n, getattr(defs, n))
        return context.window_manager.invoke_props_dialog(self, width=410)

    def _draw_foldout(self, layout, defs, prop_name, title, icon, props):
        box = layout.box()
        row = box.row(align=True)
        is_open = getattr(defs, prop_name)
        row.prop(
            defs, prop_name,
            text=title,
            icon='DOWNARROW_HLT' if is_open else 'RIGHTARROW',
            emboss=False,
        )
        row.label(text="", icon=icon)
        if is_open:
            col = box.column(align=False)
            for p in props:
                col.prop(self, p)

    def draw(self, context):
        lay = self.layout
        defs = context.window_manager.upkg_import_defaults
        paths = _PENDING_DROP or []

        hdr = lay.column(align=True)
        if len(paths) == 1:
            hdr.label(text=paths[0], icon='FILE_ARCHIVE')
        elif len(paths) > 1:
            hdr.label(text="%d unitypackage files" % len(paths), icon='FILE_ARCHIVE')
        hdr.label(text=".psd files are always saved to the export folder", icon='INFO')
        lay.separator()
        lay.prop(self, "global_scale")

        self._draw_foldout(
            lay, defs, "show_model_section", "Model", 'ARMATURE_DATA',
            ("import_models", "import_prefabs", "import_scenes", "import_animations",
             "automatic_bone_orientation", "ignore_leaf_bones", "fbx_use_anim"),
        )
        self._draw_foldout(
            lay, defs, "show_materials_section", "Materials", 'SHADING_RENDERED',
            ("convert_materials", "name_match_materials"),
        )
        self._draw_foldout(
            lay, defs, "show_textures_section", "Textures & Extras", 'TEXTURE',
            ("export_audio", "export_other", "use_collections", "skip_existing"),
        )

    def execute(self, context):
        global _PENDING_DROP, _PICKER_STATE
        paths = _PENDING_DROP
        if not paths:
            return {'CANCELLED'}
        if _JOB is not None or progress.state["active"]:
            _PENDING_DROP = None
            self.report({'ERROR'}, "An UPKGBlend import is already running")
            return {'CANCELLED'}

        defs = context.window_manager.upkg_import_defaults
        chosen_opts = {}
        for n in OPT_NAMES:
            if hasattr(self, n):
                val = getattr(self, n)
                setattr(defs, n, val)
                chosen_opts[n] = val

        prefs = context.preferences.addons[__package__].preferences
        if prefs.drop_asset_picker:
            try:
                _PICKER_STATE = _preview_package(paths[0], load_thumbnails=prefs.picker_load_thumbnails)
                _PICKER_STATE["confirmed"] = False
                _PICKER_STATE["cancelled"] = False
                bpy.ops.upkg.drop_asset_picker('INVOKE_DEFAULT')
                return {'FINISHED'}
            except Exception:
                traceback.print_exc()

        _PENDING_DROP = None
        _start_job(context, paths, chosen_opts)
        self.report({'INFO'}, "Importing in the background >.< - Sit back, and relax!")
        return {'FINISHED'}

    def cancel(self, context):
        global _PENDING_DROP
        _PENDING_DROP = None


# ============================================================ import operator
class UNITYPACKAGE_OT_import_safe_fbx_bone_orient(bpy.types.Operator, ImportHelper):
    bl_idname = "import_scene.unitypackage_safe_fbx_bone_orient"
    bl_label = "Unitypackage To Blender"
    bl_description = "Import a unitypackage file (models, materials, textures, prefabs, animations)"
    filename_ext = ".unitypackage"
    filter_glob: StringProperty(default="*.unitypackage", options={'HIDDEN'})

    filepath: StringProperty(subtype='FILE_PATH', options={'SKIP_SAVE'})
    files: CollectionProperty(type=bpy.types.OperatorFileListElement, options={'HIDDEN', 'SKIP_SAVE'})
    directory: StringProperty(subtype='DIR_PATH', options={'HIDDEN', 'SKIP_SAVE'})

    import_models: BoolProperty(name="Models (.fbx .obj .dae .gltf)", default=True)
    convert_materials: BoolProperty(name="Convert .mat to Blender materials", default=True)
    import_prefabs: BoolProperty(name="Prefabs (hierarchy, best effort)", default=True)
    import_scenes: BoolProperty(name="Scenes (.unity, can be huge)", default=False)
    import_animations: BoolProperty(name="Animations (.anim)", default=True)
    export_audio: BoolProperty(name="Export audio", default=True)
    export_other: BoolProperty(name="Export every other file as-is", default=True,
                               description="Shaders, scripts, controllers, raw .mat/.prefab/.anim copies")
    use_collections: BoolProperty(name="Organize into collections", default=True)
    skip_existing: BoolProperty(name="Skip already imported assets", default=True)
    name_match_materials: BoolProperty(
        name="Match materials by name", default=True,
        description="When a model has no explicit Unity material link, use the .mat with the same name")
    choose_folders: BoolProperty(name="Choose folders before importing", default=False)
    path_filter: StringProperty(
        name="Path filter", default="",
        description="Only import files whose Unity path contains one of these words (separate with ;)")

    automatic_bone_orientation: BoolProperty(name="Automatic bone orientation", default=True)
    ignore_leaf_bones: BoolProperty(name="Ignore leaf bones", default=False)
    fbx_use_anim: BoolProperty(name="Import FBX animation", default=True)
    global_scale: FloatProperty(name="Scale", default=1.0, min=0.0001, max=1000.0)

    def draw(self, context):
        lay = self.layout
        box = lay.box()
        box.label(text="What to import")
        box.label(text=".psd files are always saved to the export folder", icon='INFO')
        for n in WHAT_TO_IMPORT_NAMES:
            box.prop(self, n)
        box = lay.box()
        box.label(text="Selection")
        for n in ("choose_folders", "path_filter", "skip_existing", "use_collections", "name_match_materials"):
            box.prop(self, n)
        box = lay.box()
        box.label(text="FBX")
        for n in ("automatic_bone_orientation", "ignore_leaf_bones", "fbx_use_anim", "global_scale"):
            box.prop(self, n)

    def _collect_paths(self):
        raw = []
        if self.files:
            base = self.directory or (os.path.dirname(self.filepath) if self.filepath else "")
            for f in self.files:
                if f.name:
                    raw.append(os.path.join(base, f.name) if base else f.name)
        elif self.filepath:
            raw.append(self.filepath)
        out, seen = [], set()
        for p in raw:
            p = bpy.path.abspath(p)
            if p and os.path.isfile(p) and p.lower().endswith(".unitypackage"):
                k = os.path.normcase(os.path.abspath(p))
                if k not in seen:
                    seen.add(k)
                    out.append(p)
        return out

    def invoke(self, context, event):
        if self.filepath or self.files:
            return self.execute(context)
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        global _PENDING_DROP
        has_path = bool(self.filepath or self.files)
        paths = self._collect_paths()
        self.filepath = ""
        self.files.clear()
        if _JOB is not None or progress.state["active"]:
            self.report({'ERROR'}, "An UPKGBlend import is already running")
            return {'CANCELLED'}
        if not paths:
            self.report({'ERROR'}, "No .unitypackage file selected")
            return {'CANCELLED'}
        prefs = context.preferences.addons[__package__].preferences
        opts = {n: getattr(self, n) for n in OPT_NAMES}
        defs = context.window_manager.upkg_import_defaults
        for n in OPT_NAMES:
            setattr(defs, n, opts[n])
        if has_path and prefs.drop_what_to_import_dialog:
            _PENDING_DROP = paths
            bpy.ops.upkg.drop_what_to_import('INVOKE_DEFAULT')
            return {'FINISHED'}
        _start_job(context, paths, opts)
        self.report({'INFO'}, "Importing in the background >.< - Sit back, and relax!")
        return {'FINISHED'}


class UPKG_OT_open_export_folder(bpy.types.Operator):
    bl_idname = "upkg.open_export_folder"
    bl_label = "Open Export Folder"

    def execute(self, context):
        prefs = context.preferences.addons[__package__].preferences
        root = _export_root_from_prefs(prefs)
        os.makedirs(root, exist_ok=True)
        bpy.ops.wm.path_open(filepath=root)
        return {'FINISHED'}


class IO_FH_unitypackage(bpy.types.FileHandler):
    bl_idname = "IO_FH_unitypackage"
    bl_label = "Unity Package"
    bl_import_operator = "import_scene.unitypackage_safe_fbx_bone_orient"
    bl_file_extensions = ".unitypackage"

    @classmethod
    def poll_drop(cls, context):
        return context.area is not None and context.area.type == 'VIEW_3D'


def menu_func_import(self, context):
    self.layout.operator(UNITYPACKAGE_OT_import_safe_fbx_bone_orient.bl_idname, text="Unity Package (.unitypackage)")


classes = (
    UPKG_ImportDefaults,
    UnitypackageAddonPreferences,
    UPKG_FolderItem,
    UPKG_OT_select_contents,
    UPKG_AssetChoice,
    UPKG_GalleryChoice,
    UPKG_OT_asset_picker_bulk,
    UPKG_OT_gallery_toggle_active,
    UPKG_OT_drop_asset_picker,
    UPKG_OT_drop_what_to_import,
    UNITYPACKAGE_OT_import_safe_fbx_bone_orient,
    UPKG_OT_open_export_folder,
    IO_FH_unitypackage,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.WindowManager.upkg_import_defaults = bpy.props.PointerProperty(type=UPKG_ImportDefaults)
    bpy.types.TOPBAR_MT_file_import.append(menu_func_import)


def unregister():
    global _JOB, _PENDING_DROP, _PREVIEW_COLLECTION
    _PENDING_DROP = None
    _reset_preview_cache()
    if _PREVIEW_COLLECTION is not None:
        try:
            bpy.utils.previews.remove(_PREVIEW_COLLECTION)
        except Exception:
            pass
        _PREVIEW_COLLECTION = None
    if _JOB is not None:
        _JOB.cancelled = True
        try:
            _JOB.finish()
        except Exception:
            traceback.print_exc()
        _JOB = None
    progress.state["active"] = False
    try:
        bpy.types.TOPBAR_MT_file_import.remove(menu_func_import)
    except Exception:
        pass
    if hasattr(bpy.types.WindowManager, "upkg_import_defaults"):
        try:
            del bpy.types.WindowManager.upkg_import_defaults
        except Exception:
            pass
    for cls in reversed(classes):
        try:
            bpy.utils.unregister_class(cls)
        except Exception:
            pass