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
