# SPDX-License-Identifier: GPL-3.0-or-later
# UPKGBlend - Developed by N1GHTMAR3 | Version 1.3.62
# UPKGBlend - reads .unitypackage archives (no bpy needed).
# A .unitypackage is a tar(.gz) with one folder per asset, named by the asset's GUID:
#   <guid>/asset       the file itself (no extension)
#   <guid>/asset.meta  Unity import settings
#   <guid>/pathname    the original path, e.g. Assets/Avatar/Body.fbx

import os
import posixpath
import shutil
import tarfile


def _io_path(path):
    """Return a Windows extended-length path for filesystem I/O when needed.

    Keep ordinary paths everywhere else (especially Blender datablock filepaths);
    the prefix is used only for the actual copy/stat/mkdir operations.
    """
    path = os.path.abspath(os.fspath(path))
    if os.name != "nt":
        return path
    if path.startswith("\\\\?\\"):
        return path
    if path.startswith("\\\\"):
        return "\\\\?\\UNC\\" + path.lstrip("\\")
    return "\\\\?\\" + path


def ensure_directory(path):
    """Create a directory, including deeply nested Windows output paths."""
    os.makedirs(_io_path(path), exist_ok=True)


def copy_asset(src, dst):
    """Copy an asset with Windows long-path support, preserving metadata."""
    src_io, dst_io = _io_path(src), _io_path(dst)
    if not os.path.isfile(dst_io) or os.path.getsize(dst_io) != os.path.getsize(src_io):
        shutil.copy2(src_io, dst_io)


def normalized_texture_stem(filename):
    """Normalize separators/punctuation for a conservative texture fallback."""
    stem = posixpath.splitext(posixpath.basename(filename))[0].casefold()
    return "".join(ch for ch in stem if ch.isalnum())

MODEL_EXT = {".fbx", ".obj", ".dae", ".gltf", ".glb"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".tga", ".bmp", ".gif", ".dds", ".exr", ".tif", ".tiff", ".hdr"}
AUDIO_EXT = {".wav", ".mp3", ".ogg", ".aiff", ".aif", ".m4a", ".flac"}
PSD_EXT = {".psd", ".psb"}  # Blender cannot read these! they're only copied to the export folder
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


def _preflight_archive(filepath, dest, max_total_size=8 * 1024**3, max_files=250000):
    """Inspect a Unitypackage before writing files; reject oversized archives early."""
    total_size = 0
    file_count = 0
    try:
        with tarfile.open(filepath, mode="r:*") as tar:
            for member in tar:
                if not member.isreg():
                    continue
                file_count += 1
                if file_count > max_files:
                    raise ValueError(
                        "Unitypackage contains more than %d files; extraction was stopped for safety."
                        % max_files
                    )
                total_size += max(0, int(member.size))
                if max_total_size and total_size > max_total_size:
                    raise ValueError(
                        "Unitypackage expands beyond the configured %.2f GiB extraction limit. "
                        "Increase the limit in Preferences > UPKGBlend > Safety, or set it to 0 for unlimited."
                        % (max_total_size / (1024**3))
                    )
    except (tarfile.TarError, OSError) as exc:
        raise ValueError("Unable to inspect Unitypackage archive: %s" % exc) from exc

    free = shutil.disk_usage(dest).free
    if total_size > free:
        raise ValueError(
            "Not enough free disk space: package needs about %.2f GiB, but only %.2f GiB is available."
            % (total_size / (1024**3), free / (1024**3))
        )
    return total_size, file_count


def extract_iter(filepath, dest, max_total_size=8 * 1024**3, max_files=250000):
    """Stream-extract safely after checking expanded size, file count, and free space."""
    os.makedirs(dest, exist_ok=True)
    _preflight_archive(filepath, dest, max_total_size=max_total_size, max_files=max_files)
    total = os.path.getsize(filepath) or 1
    written = 0
    count = 0
    with open(filepath, "rb") as f:
        with tarfile.open(fileobj=f, mode="r|*") as tar:
            for member in tar:
                if not member.isreg():
                    continue
                count += 1
                if count > max_files:
                    raise ValueError("Unitypackage exceeded the extraction file-count safety limit.")
                if max_total_size and written + max(0, member.size) > max_total_size:
                    raise ValueError("Unitypackage exceeded the configured extraction-size limit during extraction.")
                try:
                    target = safe_join(dest, clean_unity_path(member.name))
                except ValueError:
                    continue
                os.makedirs(os.path.dirname(target), exist_ok=True)
                src = tar.extractfile(member)
                if src is None:
                    continue
                with src, open(target, "wb") as out:
                    shutil.copyfileobj(src, out, length=1024 * 1024)
                written += max(0, member.size)
                yield min(f.tell() / total, 1.0)


def scan(dest):
    """Return {guid: Entry} for Unitypackage assets, including wrapped/nested archives.

    Standard Unity exports put GUID folders directly in the archive root. Some
    distributors wrap those folders in one or more named directories; recurse
    so both layouts are supported.
    """
    entries = {}
    for root, dirs, files in os.walk(dest):
        # Do not follow symlinks and avoid descending into hidden/system folders.
        dirs[:] = sorted(
            d for d in dirs
            if not d.startswith(".") and not os.path.islink(os.path.join(root, d))
        )
        file_set = set(files)
        if "asset" not in file_set or "pathname" not in file_set:
            continue  # ignore wrapper directories, folders, and incomplete entries

        guid = os.path.basename(root)
        pn = os.path.join(root, "pathname")
        asset = os.path.join(root, "asset")
        try:
            with open(pn, "r", encoding="utf-8", errors="replace") as fh:
                unity_path = clean_unity_path(fh.readline())
            if not unity_path or not os.path.isfile(asset):
                continue
            meta = os.path.join(root, "asset.meta")
            entry = Entry(
                guid, root, asset,
                meta if os.path.isfile(meta) else None,
                unity_path,
            )
        except OSError:
            continue

        # Duplicate GUIDs should not silently replace an earlier, valid entry.
        if guid not in entries:
            entries[guid] = entry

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
