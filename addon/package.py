#2026 UKPGBlend - ADDON DEVELOPED BY XYLON THE PROTOGEN - OFFICIAL V 1.3.55
# UPKGBlend - reads .unitypackage archives (no bpy needed).
# A .unitypackage is a tar(.gz) with one folder per asset, named by the asset's GUID:
#   <guid>/asset       the file itself (no extension)
#   <guid>/asset.meta  Unity import settings
#   <guid>/pathname    the original path, e.g. Assets/Avatar/Body.fbx

import os
import posixpath
import shutil
import tarfile

MODEL_EXT = {".fbx", ".obj", ".dae", ".gltf", ".glb"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".tga", ".bmp", ".gif", ".dds", ".exr", ".tif", ".tiff", ".hdr"}
AUDIO_EXT = {".wav", ".mp3", ".ogg", ".aiff", ".aif", ".m4a", ".flac"}
PSD_EXT = {".psd", ".psb"}  # Blender cannot read these: they are only ever copied to the export folder
KIND_BY_EXT = {
    ".mat": "material", ".prefab": "prefab", ".unity": "scene", ".anim": "anim",
    ".shader": "shader", ".controller": "controller",
}


def classify(ext):
    if ext in MODEL_EXT:
        return "model"
    if ext in IMAGE_EXT:
        return "image"
    if ext in AUDIO_EXT:
        return "audio"
    if ext in PSD_EXT:
        return "psd"
    return KIND_BY_EXT.get(ext, "other")


class Entry:
    __slots__ = ("guid", "folder", "asset", "meta", "unity_path", "ext", "kind", "size")

    def __init__(self, guid, folder, asset, meta, unity_path):
        self.guid = guid
        self.folder = folder
        self.asset = asset
        self.meta = meta
        self.unity_path = unity_path
        self.ext = posixpath.splitext(unity_path)[1].lower()
        self.kind = classify(self.ext)
        self.size = os.path.getsize(asset)

    @property
    def dirname(self):
        return posixpath.dirname(self.unity_path)

    @property
    def basename(self):
        return posixpath.basename(self.unity_path)


def clean_unity_path(p):
    p = p.replace("\\", "/").strip().strip("/")
    return "/".join(x for x in p.split("/") if x not in ("", ".", ".."))


def safe_join(base, rel):
    """Join rel (unity style path) onto base and make sure the result stays inside base."""
    base_n = os.path.normpath(base)
    full = os.path.normpath(os.path.join(base_n, *rel.split("/")))
    if full != base_n and not full.startswith(base_n + os.sep):
        raise ValueError("unsafe path: " + rel)
    return full


def extract_iter(filepath, dest):
    """Stream-extract a unitypackage into dest. Yields progress 0..1 after every file."""
    total = os.path.getsize(filepath) or 1
    with open(filepath, "rb") as f:
        with tarfile.open(fileobj=f, mode="r|*") as tar:
            for member in tar:
                if not member.isreg():
                    continue
                try:
                    target = safe_join(dest, clean_unity_path(member.name))
                except ValueError:
                    continue
                os.makedirs(os.path.dirname(target), exist_ok=True)
                src = tar.extractfile(member)
                if src is None:
                    continue
                with open(target, "wb") as out:
                    shutil.copyfileobj(src, out)
                yield min(f.tell() / total, 1.0)


def scan(dest):
    """Return {guid: Entry} for every real file in an extracted package."""
    entries = {}
    for name in os.listdir(dest):
        folder = os.path.join(dest, name)
        pn = os.path.join(folder, "pathname")
        asset = os.path.join(folder, "asset")
        if not (os.path.isfile(pn) and os.path.isfile(asset)):
            continue  # folders and orphans have no asset file
        with open(pn, "r", encoding="utf-8", errors="replace") as fh:
            unity_path = clean_unity_path(fh.readline())
        if not unity_path:
            continue
        meta = os.path.join(folder, "asset.meta")
        entries[name] = Entry(name, folder, asset, meta if os.path.isfile(meta) else None, unity_path)
    return entries


def group_folders(entries, max_groups=30):
    """Group entries by folder, collapsing depth until at most max_groups remain."""
    dirs = [e.dirname.split("/") if e.dirname else [] for e in entries]
    depth = max((len(d) for d in dirs), default=0)
    while True:
        groups = {}
        for d in dirs:
            key = "/".join(d[:depth])
            groups[key] = groups.get(key, 0) + 1
        if len(groups) <= max_groups or depth <= 1:
            return sorted(groups.items())
        depth -= 1


def passes(entry, path_filter, selected_dirs):
    """path_filter: list of lowercase substrings (any must match). selected_dirs: set or None."""
    if path_filter:
        low = entry.unity_path.lower()
        if not any(p in low for p in path_filter):
            return False
    if selected_dirs is not None:
        d = entry.dirname
        if not any(d == g or d.startswith(g + "/") or g == "" for g in selected_dirs):
            return False
    return True
