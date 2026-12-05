# SPDX-License-Identifier: GPL-3.0-or-later
# UPKGBlend - Developed by N1GHTMAR3 | Version 1.3.64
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


def sha256_file(path, chunk_size=1024 * 1024):
    """Return a streaming SHA-256 digest without loading the whole asset in memory."""
    import hashlib
    digest = hashlib.sha256()
    with open(_io_path(path), "rb") as stream:
        while True:
            chunk = stream.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def copy_asset(src, dst):
    """Copy an asset with Windows long-path support and verify existing contents."""
    src_io, dst_io = _io_path(src), _io_path(dst)
    if os.path.isfile(dst_io):
        try:
            if os.path.getsize(dst_io) == os.path.getsize(src_io) and sha256_file(dst_io) == sha256_file(src_io):
                return False
        except OSError:
            pass
    os.makedirs(os.path.dirname(dst_io), exist_ok=True)
    shutil.copy2(src_io, dst_io)
    if os.path.getsize(dst_io) != os.path.getsize(src_io) or sha256_file(dst_io) != sha256_file(src_io):
        raise IOError("Copied asset failed SHA-256 verification: %s" % dst)
    return True


def _valid_unity_path(path):
    """Reject unsafe or ambiguous Unity paths instead of silently rewriting them."""
    raw = (path or "").replace("\\\\", "/").replace("\\", "/").strip()
    if not raw or "\\x00" in raw or raw.startswith("/") or raw.startswith("//"):
        return False
    if len(raw) >= 2 and raw[1] == ":":
        return False
    return all(part not in ("", ".", "..") for part in raw.split("/"))


def _valid_archive_member_path(path):
    """Validate tar member paths while allowing harmless leading './' components."""
    raw = (path or "").replace("\\\\", "/").replace("\\", "/")
    if not raw or "\\x00" in raw or raw.startswith("/") or (len(raw) >= 2 and raw[1] == ":"):
        return False
    return all(part != ".." for part in raw.split("/")) and bool(clean_unity_path(raw))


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


def extract_iter(filepath, dest, max_total_size=8 * 1024**3, max_files=250000, audit=None):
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
                    if not _valid_archive_member_path(member.name):
                        raise ValueError("unsafe or invalid archive member path")
                    target = safe_join(dest, clean_unity_path(member.name))
                except ValueError as exc:
                    if audit is not None:
                        audit.append({"archive_path": member.name, "status": "skipped_invalid_path", "detail": str(exc)})
                    continue
                os.makedirs(os.path.dirname(target), exist_ok=True)
                src = tar.extractfile(member)
                if src is None:
                    if audit is not None:
                        audit.append({"archive_path": member.name, "status": "failed", "detail": "archive member could not be read"})
                    continue
                actual = 0
                try:
                    with src, open(target, "wb") as out:
                        while True:
                            chunk = src.read(1024 * 1024)
                            if not chunk:
                                break
                            out.write(chunk)
                            actual += len(chunk)
                    if actual != int(member.size):
                        raise IOError("expected %d bytes, extracted %d" % (member.size, actual))
                except Exception as exc:
                    if audit is not None:
                        audit.append({"archive_path": member.name, "status": "failed", "detail": str(exc)})
                    try:
                        os.remove(target)
                    except OSError:
                        pass
                    continue
                written += actual
                yield min(f.tell() / total, 1.0)


def scan(dest, diagnostics=None):
    """Return {guid: Entry}; optionally report incomplete and duplicate GUID folders."""
    entries = {}
    for root, dirs, files in os.walk(dest):
        dirs[:] = sorted(d for d in dirs
                         if not d.startswith(".") and not os.path.islink(os.path.join(root, d)))
        file_set = set(files)
        if "asset" not in file_set and "pathname" not in file_set:
            continue
        guid = os.path.basename(root)
        if "asset" not in file_set or "pathname" not in file_set:
            if diagnostics is not None:
                missing = "asset" if "asset" not in file_set else "pathname"
                diagnostics.append({"guid": guid, "folder": os.path.relpath(root, dest),
                                    "status": "incomplete_guid_folder", "detail": "missing " + missing})
            continue
        pn, asset = os.path.join(root, "pathname"), os.path.join(root, "asset")
        try:
            with open(pn, "r", encoding="utf-8", errors="replace") as fh:
                raw_path = fh.readline().rstrip("\\r\\n")
            if not _valid_unity_path(raw_path):
                if diagnostics is not None:
                    diagnostics.append({"guid": guid, "status": "invalid_unity_path", "unity_path": raw_path})
                continue
            unity_path = clean_unity_path(raw_path)
            if not os.path.isfile(asset):
                if diagnostics is not None:
                    diagnostics.append({"guid": guid, "status": "missing_asset", "unity_path": unity_path})
                continue
            meta = os.path.join(root, "asset.meta")
            entry = Entry(guid, root, asset, meta if os.path.isfile(meta) else None, unity_path)
        except OSError as exc:
            if diagnostics is not None:
                diagnostics.append({"guid": guid, "status": "scan_error", "detail": str(exc)})
            continue
        if guid in entries:
            if diagnostics is not None:
                diagnostics.append({"guid": guid, "status": "duplicate_guid",
                                    "unity_path": unity_path, "kept_path": entries[guid].unity_path})
            continue
        entries[guid] = entry
    return entries


def preserve_entries_iter(entries, output_dir, extraction_audit=None, scan_diagnostics=None):
    """Yield after preserving each asset; return the completed extraction audit."""
    import json
    audit = {
        "schema_version": 1,
        "policy": "preserve_all_scanned_assets_independent_of_blender_selection",
        "summary": {},
        "assets": [],
        "archive_extraction": extraction_audit or [],
        "scan_diagnostics": scan_diagnostics or [],
    }
    claimed = {}
    counts = {}
    ordered = sorted(entries.items(), key=lambda item: (item[1].unity_path.casefold(), item[0]))
    total = len(ordered)
    for index, (guid, entry) in enumerate(ordered, 1):
        record = {"guid": guid, "path": entry.unity_path, "kind": entry.kind, "source_size": entry.size}
        try:
            key = entry.unity_path.casefold()
            dest = safe_join(output_dir, entry.unity_path)
            previous = claimed.get(key)
            if previous and previous != guid:
                dest = safe_join(output_dir, "_UPKGBlend_Conflicts/%s/%s" % (guid, entry.unity_path))
                record["collision_with_guid"] = previous
                record["status"] = "path_collision_preserved_separately"
            else:
                if os.path.isfile(_io_path(dest)):
                    if os.path.getsize(_io_path(dest)) == entry.size and sha256_file(dest) == sha256_file(entry.asset):
                        record["status"] = "already_identical"
                        record["output_path"] = entry.unity_path
                        claimed.setdefault(key, guid)
                        audit["assets"].append(record)
                        counts[record["status"]] = counts.get(record["status"], 0) + 1
                        yield index, total
                        continue
                    record["status"] = "replaced_existing_output"
                else:
                    record["status"] = "preserved"
            copy_asset(entry.asset, dest)
            record["output_path"] = os.path.relpath(dest, output_dir).replace(os.sep, "/")
            record["output_size"] = os.path.getsize(_io_path(dest))
            record["sha256"] = sha256_file(dest)
            claimed.setdefault(key, guid)
        except Exception as exc:
            record["status"] = "failed"
            record["error"] = str(exc)
        audit["assets"].append(record)
        counts[record["status"]] = counts.get(record["status"],  0) + 1
        yield index, total

    audit["summary"] = {
        "discovered": len(entries),
        "preserved_or_identical": counts.get("preserved", 0) + counts.get("already_identical", 0)
                                 + counts.get("replaced_existing_output", 0)
                                 + counts.get("path_collision_preserved_separately", 0),
        "failed": counts.get("failed", 0),
        "conflicts": counts.get("path_collision_preserved_separately", 0),
        "statuses": counts,
    }
    with open(_io_path(os.path.join(output_dir, "extraction_manifest.json")), "w", encoding="utf-8") as stream:
        json.dump(audit, stream, indent=2, ensure_ascii=False)
    return audit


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
