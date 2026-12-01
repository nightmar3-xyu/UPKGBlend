# SPDX-License-Identifier: GPL-3.0-or-later
"""Helpers for resolving UPKGBlend's registered Blender extension entry."""


def get_addon(context):
    """Return the registered UPKGBlend add-on entry, or None during early startup."""
    addons = context.preferences.addons

    # Prefer the fully-qualified extension package ID. In Blender 4.2+ this is
    # commonly bl_ext.<repository>.<extension_id>.
    package_id = __package__.rsplit(".", 1)[0]
    addon = addons.get(package_id)
    if addon is not None:
        return addon

    # Also support legacy installs and repository namespaces that differ from
    # the current repository name. Never assume the first namespace is the ID.
    for key in addons.keys():
        if key == "upkg_blend" or key.endswith(".upkg_blend"):
            return addons.get(key)
    return None


def get_preferences(context):
    addon = get_addon(context)
    return addon.preferences if addon is not None else None


def _documents_folder():
    """Return the user's Documents folder, or None if it cannot be found."""
    import os
    import sys
    if sys.platform == "win32":
        try:
            import winreg
            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
            )
            value, _kind = winreg.QueryValueEx(key, "Personal")
            winreg.CloseKey(key)
            path = os.path.expandvars(value)
            if os.path.isdir(path):
                return path
        except Exception:
            pass
    path = os.path.join(os.path.expanduser("~"), "Documents")
    return path if os.path.isdir(path) else None


def default_export_dir(package):
    """Folder used for exported files when the user has not picked one.

    Documents/UPKGBlend. If Documents cannot be found, falls back to the
    extension's own user-data folder.
    """
    import os
    docs = _documents_folder()
    if docs:
        return os.path.join(docs, "UPKGBlend")
    import bpy
    try:
        return bpy.utils.extension_path_user(package, path="exported", create=True)
    except Exception:
        return bpy.utils.user_resource('DATAFILES', path="upkg_blend_exported", create=True)
