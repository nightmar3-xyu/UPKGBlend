# SPDX-License-Identifier: GPL-3.0-or-later
# UPKGBlend - Developed by N1GHTMAR3 | Version 1.3.62

# UPKGBlend - finds the files behind Unity GUIDs on disk (no bpy needed).
#
# A loose .mat only stores its textures as GUIDs. Every Unity asset has a sibling "<file>.meta" whose second
# line is "guid: <32 hex>", so the file for a GUID is found by reading .meta files. This is the only place the
# add-on walks folders, and it is built so it can never freeze Blender:
#   * it is a generator - the caller runs a few steps per timer tick and can stop it at any moment,
#   * it only reads the first 300 bytes of a .meta (never the asset itself),
#   * it starts at the .mat's own folder and widens outwards, stopping the moment every texture is found,
#   * it never goes above the Unity "Assets" folder, and a hard file limit ends the search.

import os
import re

_GUID_RE = re.compile(rb"guid:\s*([0-9a-fA-F]{32})")
_SKIP_DIRS = {"node_modules", "__macosx"}
META_READ = 300
STEP_EVERY = 40  # yield to the caller after this many .meta files
GRACE = 1500     # extra .meta files read for optional guids (shaders) once every texture has been found


def find_assets_root(path):
    """The Unity 'Assets' folder that contains path, or None."""
    cur = os.path.abspath(path)
    while True:
        if os.path.basename(cur).lower() == "assets":
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            return None
        cur = parent


def _key(p):
    return os.path.normcase(os.path.abspath(p))


class MetaSearch:
    """Look for the assets behind `needed` guids (and opportunistically `optional` ones).

    Usage:  s = MetaSearch(dirs, needed);  for _ in s.run(): ...;  s.found == {guid: asset path}
    """

    def __init__(self, start_dirs, needed, optional=(), extra_roots=(), parents=True,
                 max_files=40000, max_up=3):
        self.needed = {g.lower() for g in needed if g}
        self.wanted = self.needed | {g.lower() for g in optional if g}
        self.start_dirs = [d for d in start_dirs if d and os.path.isdir(d)]
        self.extra_roots = [d for d in extra_roots if d and os.path.isdir(d)]
        self.parents = parents
        self.max_files = max_files
        self.max_up = max_up
        self.found = {}
        self.checked = 0        # .meta files read so far
        self.truncated = False  # stopped because max_files was reached
        self.current = ""
        self._done = set()
        self._entries = 0
        self._grace_end = None

    def complete(self):
        return self.needed.issubset(self.found)

    def _finished(self):
        """Stop when every needed guid is found and either the optional ones are too, or the grace budget is used."""
        if not self.complete():
            return False
        if self.wanted.issubset(self.found):
            return True
        if self._grace_end is None:
            self._grace_end = self.checked + GRACE
        return self.checked >= self._grace_end

    def missing(self):
        return sorted(self.needed - set(self.found))

    def roots(self):
        """Folders to search, most likely first: user folder, the .mat folders, then their parents."""
        out, seen = [], set()

        def add(p):
            k = _key(p)
            if k not in seen and os.path.isdir(p):
                seen.add(k)
                out.append(p)

        for d in self.extra_roots:
            add(d)
        for d in self.start_dirs:
            add(d)
        if self.parents:
            for d in self.start_dirs:
                top = find_assets_root(d)
                cur, up = os.path.abspath(d), 0
                while True:
                    if top is not None and _key(cur) == _key(top):
                        break
                    parent = os.path.dirname(cur)
                    if parent == cur:
                        break
                    cur, up = parent, up + 1
                    if top is None and up > self.max_up:
                        break
                    add(cur)
        return out

    def run(self):
        if not self.needed:
            return
        for root in self.roots():
            stack = [root]
            while stack:
                d = stack.pop()
                k = _key(d)
                if k in self._done:
                    continue  # already searched while scanning a folder further down
                self._done.add(k)
                self.current = d
                try:
                    it = os.scandir(d)
                except OSError:
                    continue
                subdirs = []
                with it:
                    for ent in it:
                        try:
                            if ent.is_dir(follow_symlinks=False):
                                name = ent.name.lower()
                                if not name.startswith(".") and name not in _SKIP_DIRS:
                                    subdirs.append(ent.path)
                            elif ent.name.endswith(".meta"):
                                self._read_meta(ent.path)
                        except OSError:
                            continue
                        if self.checked >= self.max_files:
                            self.truncated = True
                            return
                        if self._grace_end is not None and self.checked >= self._grace_end:
                            return
                        self._entries += 1
                        if self._entries % STEP_EVERY == 0:
                            yield
                if self._finished():
                    return
                stack.extend(reversed(subdirs))
                yield
            if self._finished():
                return

    def _read_meta(self, meta_path):
        self.checked += 1
        try:
            with open(meta_path, "rb") as f:
                head = f.read(META_READ)
        except OSError:
            return
        m = _GUID_RE.search(head)
        if not m:
            return
        guid = m.group(1).decode("ascii").lower()
        if guid in self.wanted and guid not in self.found:
            asset = meta_path[:-5]
            if os.path.isfile(asset):  # folders have a .meta too, they are not what we want
                self.found[guid] = asset
