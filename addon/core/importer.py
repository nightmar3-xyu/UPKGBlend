# SPDX-License-Identifier: GPL-3.0-or-later
# UPKGBlend - Developed by N1GHTMAR3 | Version 1.3.64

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

ADDON_PACKAGE = __package__.rsplit(".", 1)[0]

from . import build, package, progress
from .addon_utils import get_preferences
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
    "picker_asset_items": [],
    "picker_material_items": [],
    "picker_texture_items": [],
    "active_mat_guid": "",
    "active_tex_guid": "",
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


EXPORT_FOLDER_MSG = "Choose an Export Folder in the UPKGBlend preferences before importing."


def _export_root_from_prefs(prefs):
    """The folder the user chose in the preferences, or "" if none was chosen."""
    return bpy.path.abspath(prefs.export_dir) if prefs.export_dir else ""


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
    _PICKER_STATE["active_mat_guid"] = chosen
    for it in self.materials:
        if it.guid == chosen:
            it.selected = True


def _on_tex_gallery_select(self, context):
    _PICKER_STATE["active_tex_guid"] = getattr(self, "tex_gallery", "")


def _on_gallery_choice_selected(self, context):
    kind = getattr(self, "kind", "")
    key = "selected_%s_guids" % kind.lower()
    selected = _PICKER_STATE.setdefault(key, set())
    if self.selected:
        selected.add(self.guid)
    else:
        selected.discard(self.guid)


def _start_job(context, paths, opts, selected_guids=None):
    global _JOB
    prefs = get_preferences(context)
    if prefs is None:
        raise RuntimeError("UPKGBlend preferences are not available yet. Please retry after Blender finishes loading.")
    root = _export_root_from_prefs(prefs)
    if not root:
        raise RuntimeError(EXPORT_FOLDER_MSG)
    full_opts = {n: getattr(context.window_manager.upkg_import_defaults, n, True) for n in OPT_NAMES}
    full_opts.update(opts)
    full_opts["auto_link"] = prefs.auto_link_materials
    full_opts["cleanup_orphans"] = prefs.cleanup_orphans
    full_opts["max_extract_size_gb"] = prefs.max_extract_size_gb
    full_opts["prefab_import_behavior"] = prefs.prefab_import_behavior
    _JOB = Job(paths, full_opts, root, scene=context.scene, selected_guids=selected_guids)
    progress.begin()
    bpy.app.timers.register(_tick, first_interval=0.05)


def _preview_package(fp, load_thumbnails=True, max_extract_size_gb=8.0, thumbnail_limit=100):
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
    thumbnails_loaded = [0]

    def _load_icon(key_prefix, guid, src_path, ext):
        if not (load_thumbnails and pcoll is not None and thumb_dir is not None):
            return 0
        if thumbnail_limit > 0 and thumbnails_loaded[0] >= thumbnail_limit:
            return 0
        if not src_path or not os.path.isfile(src_path):
            return 0
        safe_name = re.sub(r"[^A-Za-z0-9_.-]", "_", "%s_%s%s" % (key_prefix, guid, ext or ".png"))
        tpath = os.path.join(thumb_dir, safe_name)
        try:
            shutil.copy2(src_path, tpath)
            prev = pcoll.load("%s_%s" % (key_prefix, guid), tpath, 'IMAGE')
            thumbnails_loaded[0] += 1
            return prev.icon_id
        except Exception:
            return 0

    try:
        max_bytes = int(max_extract_size_gb * (1024**3)) if max_extract_size_gb > 0 else 0
        for _ in package.extract_iter(fp, temp, max_total_size=max_bytes):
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

    # Keep the gallery in two visually consistent groups: placeholders first,
    # then assets with real image previews. This prevents icon-less entries
    # interrupting the thumbnail grid.
    mat_rows.sort(key=lambda row: (bool(row[3]), row[1].casefold()))
    tex_rows.sort(key=lambda row: (bool(row[3]), row[1].casefold()))
    mat_enum = [(g, n, path, icon, i) for i, (g, n, path, icon) in enumerate(mat_rows)]
    tex_enum = [(g, n, path, icon, i) for i, (g, n, path, icon) in enumerate(tex_rows)]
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
    import_models: BoolProperty(name="Models (.fbx .obj .dae .gltf)", default=True,
        description="Bring in the 3D models (FBX, OBJ, DAE, glTF)")
    convert_materials: BoolProperty(name="Convert .mat to Blender materials", default=True,
        description="Turn Unity materials (.mat) into Blender materials")
    import_prefabs: BoolProperty(name="Offer prefab reconstruction after import", default=True,
        description="After importing, offer to rebuild Unity prefabs (ready-made objects)")
    import_scenes: BoolProperty(name="Scenes (.unity, can be huge)", default=False,
        description="Also import Unity scenes (.unity). Can be very large")
    import_animations: BoolProperty(name="Animations (.anim)", default=True,
        description="Import Unity animation clips (.anim)")
    export_audio: BoolProperty(name="Export audio", default=True,
        description="Save the package's sound files to the export folder")
    export_other: BoolProperty(name="Export every other file as-is", default=True,
                               description="Save all other files (shaders, scripts...) to the export folder as they are")
    use_collections: BoolProperty(name="Organize into collections", default=True,
        description="Group imported objects into collections that match the Unity folders")
    skip_existing: BoolProperty(name="Skip already imported assets", default=True,
        description="Don't import assets that were already imported before")
    name_match_materials: BoolProperty(
        name="Match materials by name", default=True,
        description="If a model has no material link, use the .mat with the same name")
    choose_folders: BoolProperty(name="Choose folders before importing", default=False,
        description="Pick which folders of the package to import before it starts")
    path_filter: StringProperty(
        name="Path filter", default="",
        description="Only import files whose path contains these words. Separate with ;")

    automatic_bone_orientation: BoolProperty(name="Automatic bone orientation", default=True,
        description="Rotate bones to match Blender's bone direction")
    ignore_leaf_bones: BoolProperty(name="Ignore leaf bones", default=False,
        description="Skip the tiny end bones that only mark where a bone ends")
    fbx_use_anim: BoolProperty(name="Import FBX animation", default=True,
        description="Also import animation stored inside FBX files")
    global_scale: FloatProperty(name="Scale", default=1.0, min=0.0001, max=1000.0,
        description="Make models bigger or smaller when imported (1.0 = original size)")

    # Categorized dropdown foldout states (Stage 1)
    show_model_section: BoolProperty(name="Model", default=True,
        description="Show or hide this section")
    show_materials_section: BoolProperty(name="Materials", default=False,
        description="Show or hide this section")
    show_textures_section: BoolProperty(name="Textures & Extras", default=False,
        description="Show or hide this section")

    # Stage 2 dropdown states
    show_material_thumbs: BoolProperty(name="Material Gallery", default=False,
        description="Show or hide this section")
    show_texture_thumbs: BoolProperty(name="Texture Gallery", default=False,
        description="Show or hide this section")
    show_lights_list: BoolProperty(name="Lights & Cameras List", default=False,
        description="Show or hide this section")
    show_anims_list: BoolProperty(name="Animations List", default=False,
        description="Show or hide this section")


class UnitypackageAddonPreferences(bpy.types.AddonPreferences):
    bl_idname = ADDON_PACKAGE

    export_dir: StringProperty(
        name="Export Folder",
        description="Folder where textures, audio and other files are saved. You must choose one before importing",
        subtype='DIR_PATH',
        default="",
    ) # type: ignore

    drop_what_to_import_dialog: BoolProperty(
        name="Show 'What to import' dialog on drag & drop",
        description="Show a window to choose what to import when you drag a .unitypackage into the viewport",
        default=False,
    ) # type: ignore

    drop_asset_picker: BoolProperty(
        name="Show Scenes / Prefabs / Models picker step",
        description="In that window, add a step to pick specific Scenes, Prefabs or Models",
        default=True,
    ) # type: ignore

    picker_load_thumbnails: BoolProperty(
        name="Load material & texture thumbnails in picker",
        description="Show preview pictures of materials and textures. Turn off if the window opens slowly",
        default=True,
    ) # type: ignore

    picker_thumbnail_limit: IntProperty(
        name="Maximum thumbnails to load",
        description="Most previews to load. 0 means no limit",
        default=100, min=0, max=2000,
    ) # type: ignore

    picker_detailed_stats: BoolProperty(
        name="Show detailed package counts in picker",
        description="Show extra counts (animations, audio) in the summary",
        default=True,
    ) # type: ignore

    prefab_import_behavior: EnumProperty(
        name="Prefab Import Behavior",
        description="When to rebuild the prefabs found in the package",
        items=(
            ("ASK", "Ask after package import", "Show a window after the import so you can pick prefabs"),
            ("AUTO", "Automatically load all prefabs", "Rebuild every supported prefab without asking"),
            ("NEVER", "Never load prefabs automatically", "Keep the prefab files but do not rebuild them"),
        ),
        default="ASK",
    ) # type: ignore

    experimental_features: BoolProperty(
        name="Enable experimental features",
        description="Show unfinished tools in the panel. They may change or break",
        default=False,
    ) # type: ignore

    max_extract_size_gb: FloatProperty(
        name="Maximum extracted size (GiB)",
        description="Blocks packages that unpack to more than this size. 0 turns the limit off",
        default=8.0, min=0.0, max=1024.0,
    ) # type: ignore

    auto_link_materials: BoolProperty(
        name="Auto-link materials and textures",
        description="Find each model's materials and textures automatically so nothing turns pink. Missing ones are listed in import_log.txt",
        default=True,
    ) # type: ignore
    cleanup_orphans: BoolProperty(
        name="Remove unused placeholder materials/images",
        description="Remove empty placeholder materials and images left over from the import. Only import data is removed",
        default=True,
    ) # type: ignore

    mat_search_parents: BoolProperty(
        name="Search parent folders for textures",
        description="When importing a single .mat, also look in the folders above it for textures",
        default=True,
    ) # type: ignore
    mat_search_limit: IntProperty(
        name="Max files to inspect",
        description="Safety limit for the texture search. Lower it on slow disks",
        default=40000, min=1000, max=1000000,
    ) # type: ignore

    def draw(self, context):
        lay = self.layout
        lay.prop(self, "export_dir")
        if not self.export_dir:
            lay.label(text="Choose an export folder before importing.", icon='ERROR')
        box = lay.box()
        box.label(text="Drag & drop")
        box.prop(self, "drop_what_to_import_dialog")
        row = box.row()
        row.enabled = self.drop_what_to_import_dialog
        row.prop(self, "drop_asset_picker")
        row2 = box.row()
        row2.enabled = self.drop_what_to_import_dialog and self.drop_asset_picker
        row2.prop(self, "picker_load_thumbnails")
        row_thumb_limit = box.row()
        row_thumb_limit.enabled = self.drop_what_to_import_dialog and self.drop_asset_picker and self.picker_load_thumbnails
        row_thumb_limit.prop(self, "picker_thumbnail_limit")
        row3 = box.row()
        row3.enabled = self.drop_what_to_import_dialog and self.drop_asset_picker
        row3.prop(self, "picker_detailed_stats")
        box = lay.box()
        box.label(text="Prefab reconstruction", icon='OUTLINER_COLLECTION')
        box.prop(self, "prefab_import_behavior")
        box.label(text="\"Ask after import\" is best for large packages.", icon='INFO')

        box = lay.box()
        box.label(text="Materials and textures")
        box.prop(self, "auto_link_materials")
        row = box.row()
        row.enabled = self.auto_link_materials
        row.prop(self, "cleanup_orphans")
        box = lay.box()
        box.label(text="Safety")
        box.prop(self, "max_extract_size_gb")
        box.label(text="Packages with more than 250,000 files are always blocked.", icon='INFO')

        box = lay.box()
        box.label(text="Danger Zone", icon='ERROR')
        box.prop(self, "experimental_features", toggle=True, icon='EXPERIMENTAL')
        if self.experimental_features:
            exp = box.column(align=True)
            exp.label(text="Experimental tools", icon='EXPERIMENTAL')
            exp.label(text="Loose .mat import", icon='MATERIAL')
            exp.prop(self, "mat_search_parents")
            exp.prop(self, "mat_search_limit")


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
        self.request_prefab_dialog = False
        self.pending_prefabs = []
        self.pending_prefab_selection = set()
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
        self.mat_alias_ents = {}
        self.tex_by_name = {}
        self.tex_by_stem = {}
        self.file_ok = {}
        self.cur_mat = ""
        self.problem_total = 0
        self.fresh_mats, self.fresh_imgs = set(), set()
        # Migrate older UPKGBlend materials even when Skip Existing is disabled.
        # This is deliberately conservative and only removes recognizable legacy
        # Geometry-shadow / Layer-Weight-rim networks.
        for m in bpy.data.materials:
            if "upkg_guid" in m:
                try:
                    build.cleanup_legacy_material_nodes(m)
                except Exception as ex:
                    self.logs.append("Material cleanup skipped for %s: %s" % (m.name, ex))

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
        # Use the exact destination chosen by the preservation pass. This is
        # important when two GUIDs share a Unity pathname: the second asset
        # lives under _UPKGBlend_Conflicts and must not overwrite the first.
        rel = getattr(self, "preserved_paths", {}).get(e.guid, e.unity_path)
        dest = package.safe_join(self.out_dir, rel)
        package.ensure_directory(os.path.dirname(dest))
        package.copy_asset(e.asset, dest)
        return dest

    def _coll(self, e):
        sc = self._target_scene()
        base_coll = sc.collection if sc is not None else bpy.data.collections.new("UPKGBlend")
        root = self.root if getattr(self, "root", None) is not None else base_coll
        if not self.o["use_collections"]:
            return root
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
        extraction_audit = []
        scan_diagnostics = []
        self.set(0.0, "Extracting package archive")
        yield
        max_gb = float(o.get("max_extract_size_gb", 8.0))
        max_bytes = int(max_gb * (1024**3)) if max_gb > 0 else 0
        for frac in package.extract_iter(fp, self.temp, max_total_size=max_bytes, audit=extraction_audit):
            self.set(0.15 * frac, "Extracting archive %d%%" % int(frac * 100))
            yield
        entries = self.entries = package.scan(self.temp, diagnostics=scan_diagnostics)
        if not entries:
            raise ValueError(
                "%s: the archive was extracted, but no Unitypackage GUID folders "
                "containing both 'asset' and 'pathname' were found. The file may "
                "be an extra-compressed wrapper, a project/ZIP archive, or an "
                "unsupported Unitypackage layout." % pkg_name
            )
        # Preserve every scanned source asset before applying Blender import
        # selections. Import checkboxes control Blender reconstruction only.
        self.set(0.15, "Preserving all package assets")
        yield
        preservation = package.preserve_entries_iter(
            entries, self.out_dir,
            extraction_audit=extraction_audit,
            scan_diagnostics=scan_diagnostics,
        )
        while True:
            try:
                preserved, total_assets = next(preservation)
                frac = preserved / max(total_assets, 1)
                self.set(0.15 + 0.10 * frac,
                         "Preserving package assets %d/%d" % (preserved, total_assets))
                yield
            except StopIteration as completed:
                extraction_report = completed.value
                break
        self.preserved_paths = {
            item["guid"]: item["output_path"]
            for item in extraction_report.get("assets", [])
            if item.get("output_path")
        }
        if extraction_report["summary"].get("failed", 0):
            self.log("Extraction preservation: %d assets failed; see extraction_manifest.json"
                     % extraction_report["summary"]["failed"])

        # Index material and texture paths for both automatic and manual
        # name-matching modes. The index is also used to resolve FBX slot
        # aliases such as "Body" -> "Base Body".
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
        if o.get("export_other", True):
            work += [("raw_prefab", e, 0.2) for e in by_kind.get("prefab", [])]
        if o["export_audio"]:
            work += [("raw", e, 0.3) for e in by_kind.get("audio", [])]
        if o["convert_materials"]:
            work += [("material", e, 1.0) for e in by_kind.get("material", [])]
        if o["import_models"]:
            work += [("model", e, 2.0 + e.size / 1e6 * 3.0) for e in by_kind.get("model", [])]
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
        if sc is not None:
            self.root = bpy.data.collections.new(pkg_name)
            try:
                self.root.color_tag = 'COLOR_02'  # Orange package collection
            except (AttributeError, TypeError):
                pass
            sc.collection.children.link(self.root)
        else:
            self.root = None
        self.colls = {}

        done = 0.0
        for i, (kind, e, w) in enumerate(work):
            if self.cancelled:
                return
            self.set(0.25 + 0.75 * done / total, "%s (%d/%d)" % (e.basename, i + 1, len(work)))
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

        # Prefab reconstruction is intentionally deferred until the regular
        # package import has completed. This avoids making the main import
        # screen responsible for potentially expensive hierarchy building.
        prefab_entries = by_kind.get("prefab", []) if o.get("import_prefabs", True) else []
        behavior = o.get("prefab_import_behavior", "ASK")
        if prefab_entries and behavior != "NEVER":
            self.pending_prefabs = list(prefab_entries)
            if behavior == "ASK":
                self.pending_prefab_selection = {e.guid for e in prefab_entries}
                self.waiting = True
                self.request_prefab_dialog = True
                self.set(0.98, "Main import complete - waiting for prefab selection")
                yield
                while self.waiting:
                    yield
                selected = set(self.pending_prefab_selection)
            else:
                selected = {e.guid for e in prefab_entries}

            selected_entries = [e for e in prefab_entries if e.guid in selected]
            total_prefabs = len(selected_entries) or 1
            for index, e in enumerate(selected_entries):
                if self.cancelled:
                    return
                self.set(0.99 + 0.01 * (index / total_prefabs),
                         "Reconstructing prefab %d/%d: %s" % (index + 1, len(selected_entries), e.basename))
                self.flush = True
                yield
                try:
                    self._h_prefab(e)
                    if self.status.get(e.guid) in (None, "ok"):
                        self.status[e.guid] = "prefab reconstructed"
                except Exception as ex:
                    traceback.print_exc()
                    self.stat["errors"] += 1
                    self.status[e.guid] = "error"
                    self.log("%s: prefab reconstruction failed: %s" % (e.unity_path, ex))
                yield
            self.pending_prefabs = []
            self.pending_prefab_selection = set()

        self._write_reports(pkg_name, entries)

    def _h_raw_prefab(self, e):
        self._mirror(e)
        self.stat["raw"] += 1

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
        elif o["name_match_materials"] and o["convert_materials"]:
            self._name_match_materials(e, new)
        self.stat["models"] += 1

    def _h_prefab(self, e):
        data = ua.parse_prefab(e.asset)
        if data is None:
            if self.o.get("export_other", True):
                try:
                    self._mirror(e)
                    self.log("%s: binary-serialized prefab cannot be reconstructed; preserved in the export folder" % e.unity_path)
                    self.status[e.guid] = "preserved raw (binary prefab; not reconstructed)"
                    self.stat["raw"] += 1
                except OSError as ex:
                    self.log("%s: binary prefab could not be preserved (%s)" % (e.unity_path, ex))
                    self.status[e.guid] = "error"
                    self.stat["errors"] += 1
            else:
                self.log("%s: binary-serialized prefab cannot be reconstructed; enable 'Export every other file as-is' to preserve it" % e.unity_path)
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
        is_prefab = e.kind == "prefab"
        coll = bpy.data.collections.new(("Prefab " if is_prefab else "Scene ") + name)
        if is_prefab:
            try:
                coll.color_tag = 'COLOR_05'  # Blue prefab collection
            except (AttributeError, TypeError):
                pass
        sc = self._target_scene()
        parent_coll = self.root if self.root is not None else (sc.collection if sc else None)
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
        self.mat_ents, self.mat_alias_ents = {}, {}
        self.tex_by_name, self.tex_by_stem, self.tex_by_normalized_stem = {}, {}, {}
        self.bad.clear()
        self.problems = {}
        for e in self.entries.values():
            if e.kind == "material":
                key = build.norm_name(posixpath.splitext(e.basename)[0])
                self.mat_ents.setdefault(key, []).append(e)
                # Unity avatar packages commonly name FBX slots "Body",
                # "Head", "Eyes", etc., while the corresponding .mat files
                # are named "Base Body", "Base Head", "Base Eyes". Treat
                # that prefix (and an optional SFW suffix) as a conservative
                # alias; do not weaken exact-name matching.
                alias = key
                if alias.startswith("base"):
                    alias = alias[4:]
                if alias.endswith("sfw"):
                    alias = alias[:-3]
                if alias and alias != key:
                    self.mat_alias_ents.setdefault(alias, []).append(e)
            elif e.kind in ("image", "psd"):
                low = e.basename.lower()
                self.tex_by_name.setdefault(low, []).append(e)
                stem = posixpath.splitext(low)[0]
                self.tex_by_stem.setdefault(stem, []).append(e)
                normalized = package.normalized_texture_stem(e.basename)
                if normalized:
                    self.tex_by_normalized_stem.setdefault(normalized, []).append(e)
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
                    resolved[old.name] = self._match_material(old, ref, e.basename)
                    if resolved[old.name] is None:
                        self.cur_mat = old.name
                        self._repair_textures(old, ref)
                new = resolved[old.name]
                if new is not None:
                    slot.material = new
                    replaced.append(old)
        self._remove_replaced_materials(replaced)

    def _name_match_materials(self, e, new_objs):
        """Apply conservative .mat name aliases when automatic texture repair is off."""
        resolved, replaced = {}, []
        for ob in new_objs:
            if ob.type != 'MESH':
                continue
            for slot in ob.material_slots:
                old = slot.material
                if old is None or "upkg_guid" in old:
                    continue
                if old.name not in resolved:
                    resolved[old.name] = self._match_material(old, e.dirname, e.basename)
                new = resolved[old.name]
                if new is not None:
                    slot.material = new
                    replaced.append(old)
        self._remove_replaced_materials(replaced)

    @staticmethod
    def _remove_replaced_materials(replaced):
        for old in replaced:
            try:
                if old.users == 0:
                    bpy.data.materials.remove(old)
            except ReferenceError:
                pass

    def _match_material(self, mat, ref_dir, model_name=""):
        if not (self.o["convert_materials"] and self.o["name_match_materials"]):
            return None
        key = build.norm_name(mat.name)
        ents = self.mat_ents.get(key)
        used_alias = not bool(ents)
        if not ents:
            ents = self.mat_alias_ents.get(key)
        if not ents:
            return None

        # If a base material has both regular and SFW variants, choose the
        # variant corresponding to the FBX being imported. Keep exact matches
        # preferred above; this preference applies only to alias candidates.
        if len(ents) > 1 and key not in self.mat_ents:
            is_sfw_model = "sfw" in (model_name or "").lower()
            sfw = [en for en in ents if "sfw" in en.basename.lower()]
            regular = [en for en in ents if "sfw" not in en.basename.lower()]
            preferred = sfw if is_sfw_model else regular
            if preferred:
                ents = preferred
        chosen = self._closest(ents, ref_dir)
        if used_alias:
            self.log("Material name alias: FBX '%s' -> Unity '%s' (%s)" %
                     (mat.name, posixpath.splitext(chosen.basename)[0], chosen.unity_path))
        return self._material_for(chosen.guid)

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
        # Preserve the original exact-name behavior as the first and strongest
        # match. Normalized matching is only a fallback for spaces, underscores,
        # hyphens and punctuation differences in Unity/FBX texture references.
        for table, key in ((self.tex_by_name, base), (self.tex_by_stem, stem)):
            readable = [c for c in table.get(key, ()) if c.kind == "image"]
            if readable:
                return self._closest(readable, ref_dir)
        lst = self.tex_by_name.get(base) or self.tex_by_stem.get(stem)
        if lst:
            return self._closest(lst, ref_dir)

        normalized = package.normalized_texture_stem(base)
        candidates = self.tex_by_normalized_stem.get(normalized, []) if normalized else []
        readable = [c for c in candidates if c.kind == "image"]
        candidates = readable or candidates
        if not candidates:
            return None
        if len(candidates) == 1:
            return candidates[0]

        # For normalized-only matches, do not guess if two candidates are
        # equally close to the material's folder. This avoids cross-linking
        # similarly named outfit textures.
        ref = ref_dir.split("/") if ref_dir else []
        def score(en):
            parts = en.dirname.split("/") if en.dirname else []
            common = 0
            for a, b in zip(ref, parts):
                if a != b:
                    break
                common += 1
            return (common, -len(parts))
        ranked = sorted(((score(c), c) for c in candidates), key=lambda item: item[0], reverse=True)
        if len(ranked) > 1 and ranked[0][0] == ranked[1][0]:
            return None
        return ranked[0][1]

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
            self.logs.append("could not write reports: %s" % ex)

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
        _status_text(msg)


_CLEAR_TIMER = None


def _status_text(msg):
    try:
        for win in bpy.context.window_manager.windows:
            win.workspace.status_text_set(msg)

        def clear():
            for win in bpy.context.window_manager.windows:
                win.workspace.status_text_set(None)
            return None
        global _CLEAR_TIMER
        if _CLEAR_TIMER is not None and bpy.app.timers.is_registered(_CLEAR_TIMER):
            bpy.app.timers.unregister(_CLEAR_TIMER)
        _CLEAR_TIMER = clear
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
            if job.request_prefab_dialog:
                job.request_prefab_dialog = False
                _open_prefab_dialog()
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


def _open_prefab_dialog():
    try:
        wm = bpy.context.window_manager
        with bpy.context.temp_override(window=wm.windows[0]):
            bpy.ops.upkg.prefabs_found('INVOKE_DEFAULT')
    except Exception:
        traceback.print_exc()
        if _JOB:
            _JOB.pending_prefab_selection = set()
            _JOB.waiting = False


# ============================================================ post-import prefab picker
class UPKG_PrefabChoice(bpy.types.PropertyGroup):
    guid: StringProperty()
    name: StringProperty()
    path: StringProperty()
    selected: BoolProperty(default=True)


class UPKG_UL_prefab_list(bpy.types.UIList):
    bl_idname = "UPKG_UL_prefab_list"

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        row.prop(item, "selected", text="")
        col = row.column(align=True)
        col.label(text=item.name, icon='OUTLINER_COLLECTION')
        col.label(text=item.path, icon='FILE_FOLDER')


class UPKG_OT_prefabs_found(bpy.types.Operator):
    bl_idname = "upkg.prefabs_found"
    bl_label = "Prefabs Found"
    bl_description = "Choose which prefabs to rebuild"

    items: CollectionProperty(type=UPKG_PrefabChoice)
    active_index: IntProperty(default=0)

    def invoke(self, context, event):
        if _JOB is None or not _JOB.pending_prefabs:
            return {'CANCELLED'}
        self.items.clear()
        for entry in _JOB.pending_prefabs:
            item = self.items.add()
            item.guid = entry.guid
            item.name = os.path.splitext(entry.basename)[0]
            item.path = entry.unity_path
            item.selected = True
        self.active_index = 0
        return context.window_manager.invoke_props_dialog(self, width=620)

    def draw(self, context):
        layout = self.layout
        layout.label(text="The main package import is complete.", icon='CHECKMARK')
        layout.label(text="Select prefab hierarchies to reconstruct. Large prefabs may take additional time.", icon='INFO')
        layout.label(text="%d prefabs detected" % len(self.items), icon='OUTLINER_COLLECTION')
        layout.template_list("UPKG_UL_prefab_list", "prefab_found", self, "items", self, "active_index", rows=7)

    def execute(self, context):
        if _JOB is not None:
            _JOB.pending_prefab_selection = {item.guid for item in self.items if item.selected}
            _JOB.waiting = False
        return {'FINISHED'}

    def cancel(self, context):
        # Closing the dialog means skip reconstruction, not cancel the package import.
        if _JOB is not None:
            _JOB.pending_prefab_selection = set()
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
        return context.window_manager.invoke_props_dialog(self, width=700)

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
    kind: StringProperty()
    selected: BoolProperty(default=False, update=_on_gallery_choice_selected)


class UPKG_AnimationChoice(bpy.types.PropertyGroup):
    name: StringProperty()


class UPKG_UL_animation_list(bpy.types.UIList):
    bl_idname = "UPKG_UL_animation_list"

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        row.label(text=item.name, icon='ACTION')


class UPKG_OT_asset_picker_bulk(bpy.types.Operator):
    bl_idname = "upkg.asset_picker_bulk"
    bl_label = "Select Bulk"
    bl_options = {'INTERNAL'}

    select_all: BoolProperty(default=True)

    def execute(self, context):
        cur_tab = _PICKER_STATE.get("active_asset_tab", "SCENES")
        for item in _PICKER_STATE.get("picker_asset_items", []):
            if item.kind == cur_tab:
                item.selected = self.select_all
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
    animations: CollectionProperty(type=UPKG_AnimationChoice)
    anim_index: IntProperty(default=0)
    mat_gallery: EnumProperty(
        name="Material Gallery",
        items=_mat_enum_items,
        update=_on_mat_gallery_select,
    )
    tex_gallery: EnumProperty(
        name="Texture Gallery",
        items=_tex_enum_items,
        update=_on_tex_gallery_select,
    )

    def invoke(self, context, event):
        global _PICKER_STATE
        self.assets.clear()
        self.materials.clear()
        self.textures.clear()
        self.animations.clear()
        _PICKER_STATE["picker_asset_items"] = []
        _PICKER_STATE["picker_material_items"] = []
        _PICKER_STATE["picker_texture_items"] = []
        _PICKER_STATE["selected_mat_guids"] = set()
        _PICKER_STATE["selected_tex_guids"] = set()
        _PICKER_STATE["active_mat_guid"] = ""
        _PICKER_STATE["active_tex_guid"] = ""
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
                _PICKER_STATE["picker_asset_items"].append(it)
        _PICKER_STATE["active_asset_tab"] = self.tab
        for guid, mname, mpath, icon_id in _PICKER_STATE.get("materials", []):
            mit = self.materials.add()
            mit.guid = guid
            mit.name = mname
            mit.path = mpath
            mit.icon_id = icon_id
            mit.kind = "mat"
            mit.selected = False
            _PICKER_STATE["picker_material_items"].append(mit)
        for guid, tname, tpath, icon_id in _PICKER_STATE.get("textures", []):
            tit = self.textures.add()
            tit.guid = guid
            tit.name = tname
            tit.path = tpath
            tit.icon_id = icon_id
            tit.kind = "tex"
            tit.selected = False
            _PICKER_STATE["picker_texture_items"].append(tit)
        for aname in _PICKER_STATE.get("anims", []):
            anim = self.animations.add()
            anim.name = aname
        self.anim_index = 0
        self.tab = chosen_default or 'SCENES'
        return context.window_manager.invoke_props_dialog(self, width=700)

    def _draw_gallery(self, layout, prefs, items, gallery_prop, mode):
        box = layout.box()
        if not items:
            box.label(text="No items found in package")
            return

        # One material per row keeps previews and labels aligned regardless of
        # whether a thumbnail exists. Empty previews reserve the same width.
        rows = box.column(align=True)
        for it in items:
            row = rows.row(align=True)
            split = row.split(factor=0.16, align=True)
            preview = split.row(align=True)
            if prefs.picker_load_thumbnails and it.icon_id:
                preview.template_icon(icon_value=it.icon_id, scale=2.5)
            else:
                preview.label(text="", icon='MATERIAL' if mode == "MAT" else 'TEXTURE')
            split.prop(it, "selected", text=it.name)

    def draw(self, context):
        lay = self.layout
        prefs = get_preferences(context)
        if prefs is None:
            lay.label(text="UPKGBlend preferences are initializing...", icon="INFO")
            return
        defs = context.window_manager.upkg_import_defaults
        lay.label(text=_PICKER_STATE.get("package_name", ""), icon='FILE_ARCHIVE')

        row = lay.row(align=True)
        for tag, label, icon in (
            ('SCENES', "Scenes (%d)" % len(_PICKER_STATE.get("scenes", [])), 'SCENE_DATA'),
            ('PREFABS', "Prefabs (%d)" % len(_PICKER_STATE.get("prefabs", [])), 'OUTLINER_OB_GROUP_INSTANCE'),
            ('MODELS', "Models (%d)" % len(_PICKER_STATE.get("models", [])), 'MESH_DATA'),
        ):
            row.prop_enum(self, "tab", tag, text=label, icon=icon)

        _PICKER_STATE["active_asset_tab"] = self.tab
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
            if not self.animations:
                abox.label(text="No animations found")
            else:
                # A bounded UIList keeps long clip lists from stretching the
                # What to Import dialog across the screen.
                abox.template_list(
                    "UPKG_UL_animation_list", "upkg_animation_names",
                    self, "animations", self, "anim_index",
                    rows=4, maxrows=4, type='DEFAULT',
                )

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

    global_scale: FloatProperty(name="Scale", default=1.0, min=0.0001, max=1000.0,
        description="Make models bigger or smaller when imported (1.0 = original size)")

    import_models: BoolProperty(name="Models (.fbx .obj .dae .gltf)", default=True,
        description="Bring in the 3D models (FBX, OBJ, DAE, glTF)")
    import_prefabs: BoolProperty(name="Offer prefab reconstruction after import", default=True,
        description="After importing, offer to rebuild Unity prefabs (ready-made objects)")
    import_scenes: BoolProperty(name="Scenes (.unity, can be huge)", default=False,
        description="Also import Unity scenes (.unity). Can be very large")
    import_animations: BoolProperty(name="Animations (.anim)", default=True,
        description="Import Unity animation clips (.anim)")
    automatic_bone_orientation: BoolProperty(name="Automatic bone orientation", default=True,
        description="Rotate bones to match Blender's bone direction")
    ignore_leaf_bones: BoolProperty(name="Ignore leaf bones", default=False,
        description="Skip the tiny end bones that only mark where a bone ends")
    fbx_use_anim: BoolProperty(name="Import FBX animation", default=True,
        description="Also import animation stored inside FBX files")

    convert_materials: BoolProperty(name="Convert .mat to Blender materials", default=True,
        description="Turn Unity materials (.mat) into Blender materials")
    name_match_materials: BoolProperty(name="Match materials by name", default=True,
        description="If a model has no material link, use the .mat with the same name")

    export_audio: BoolProperty(name="Export audio", default=True,
        description="Save the package's sound files to the export folder")
    export_other: BoolProperty(name="Export every other file as-is", default=True,
                               description="Save all other files (shaders, scripts...) to the export folder as they are")
    use_collections: BoolProperty(name="Organize into collections", default=True,
        description="Group imported objects into collections that match the Unity folders")
    skip_existing: BoolProperty(name="Skip already imported assets", default=True,
        description="Don't import assets that were already imported before")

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

        prefs = get_preferences(context)
        if prefs is None:
            self.report({'ERROR'}, "UPKGBlend preferences are not ready. Please retry in a moment.")
            return {'CANCELLED'}
        if prefs.drop_asset_picker:
            try:
                _PICKER_STATE = _preview_package(
                    paths[0], load_thumbnails=prefs.picker_load_thumbnails,
                    max_extract_size_gb=prefs.max_extract_size_gb,
                    thumbnail_limit=prefs.picker_thumbnail_limit,
                )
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
    bl_description = "Import a .unitypackage file into Blender"
    filename_ext = ".unitypackage"
    filter_glob: StringProperty(default="*.unitypackage", options={'HIDDEN'})

    filepath: StringProperty(subtype='FILE_PATH', options={'SKIP_SAVE'})
    files: CollectionProperty(type=bpy.types.OperatorFileListElement, options={'HIDDEN', 'SKIP_SAVE'})
    directory: StringProperty(subtype='DIR_PATH', options={'HIDDEN', 'SKIP_SAVE'})

    import_models: BoolProperty(name="Models (.fbx .obj .dae .gltf)", default=True,
        description="Bring in the 3D models (FBX, OBJ, DAE, glTF)")
    convert_materials: BoolProperty(name="Convert .mat to Blender materials", default=True,
        description="Turn Unity materials (.mat) into Blender materials")
    import_prefabs: BoolProperty(name="Offer prefab reconstruction after import", default=True,
        description="After importing, offer to rebuild Unity prefabs (ready-made objects)")
    import_scenes: BoolProperty(name="Scenes (.unity, can be huge)", default=False,
        description="Also import Unity scenes (.unity). Can be very large")
    import_animations: BoolProperty(name="Animations (.anim)", default=True,
        description="Import Unity animation clips (.anim)")
    export_audio: BoolProperty(name="Export audio", default=True,
        description="Save the package's sound files to the export folder")
    export_other: BoolProperty(name="Export every other file as-is", default=True,
                               description="Save all other files (shaders, scripts...) to the export folder as they are")
    use_collections: BoolProperty(name="Organize into collections", default=True,
        description="Group imported objects into collections that match the Unity folders")
    skip_existing: BoolProperty(name="Skip already imported assets", default=True,
        description="Don't import assets that were already imported before")
    name_match_materials: BoolProperty(
        name="Match materials by name", default=True,
        description="If a model has no material link, use the .mat with the same name")
    choose_folders: BoolProperty(name="Choose folders before importing", default=False,
        description="Pick which folders of the package to import before it starts")
    path_filter: StringProperty(
        name="Path filter", default="",
        description="Only import files whose path contains these words. Separate with ;")

    automatic_bone_orientation: BoolProperty(name="Automatic bone orientation", default=True,
        description="Rotate bones to match Blender's bone direction")
    ignore_leaf_bones: BoolProperty(name="Ignore leaf bones", default=False,
        description="Skip the tiny end bones that only mark where a bone ends")
    fbx_use_anim: BoolProperty(name="Import FBX animation", default=True,
        description="Also import animation stored inside FBX files")
    global_scale: FloatProperty(name="Scale", default=1.0, min=0.0001, max=1000.0,
        description="Make models bigger or smaller when imported (1.0 = original size)")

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
        prefs = get_preferences(context)
        if prefs is None:
            self.report({'ERROR'}, "UPKGBlend preferences are not ready. Please retry in a moment.")
            return {'CANCELLED'}
        if not _export_root_from_prefs(prefs):
            self.report({'ERROR'}, EXPORT_FOLDER_MSG)
            return {'CANCELLED'}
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
    bl_description = "Open the folder where exported files are saved"

    def execute(self, context):
        prefs = get_preferences(context)
        if prefs is None:
            self.report({'ERROR'}, "UPKGBlend preferences are not ready. Please retry in a moment.")
            return {'CANCELLED'}
        root = _export_root_from_prefs(prefs)
        if not root:
            self.report({'ERROR'}, EXPORT_FOLDER_MSG)
            return {'CANCELLED'}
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
    UPKG_PrefabChoice,
    UPKG_UL_prefab_list,
    UPKG_OT_prefabs_found,
    UnitypackageAddonPreferences,
    UPKG_FolderItem,
    UPKG_OT_select_contents,
    UPKG_AssetChoice,
    UPKG_GalleryChoice,
    UPKG_AnimationChoice,
    UPKG_UL_animation_list,
    UPKG_OT_asset_picker_bulk,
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
    for fn in (_tick, _CLEAR_TIMER):
        if fn is not None and bpy.app.timers.is_registered(fn):
            bpy.app.timers.unregister(fn)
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