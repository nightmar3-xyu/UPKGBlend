# Changelog

## 1.3.64

- Removed the startup banner and console output; messages now go to the import log and status bar.
- Removed the default export folder. The add-on no longer touches the Documents folder or its own data folders: the user chooses the Export Folder in Preferences, and importing is blocked with a clear message until one is set.

## 1.3.63

- Added an independent package-preservation pass that copies every valid scanned Unitypackage asset, regardless of Blender import-category, folder, or content-picker selections.
- Preserves original Unity asset paths and unknown file extensions.
- Added `extraction_manifest.json` with per-asset preservation status, SHA-256 digests, archive extraction failures, and incomplete/invalid GUID-folder diagnostics.
- Added streaming SHA-256 verification; existing files are reused only when their contents match, not merely their sizes.
- Detects duplicate destination paths and preserves colliding assets separately under `_UPKGBlend_Conflicts`.
- Reports invalid archive member paths and failed/incomplete asset reads rather than silently discarding them.
- Kept Blender import selections and reconstruction handlers separate from raw package preservation.


## 1.3.62

- Added Windows extended-length path handling for mirrored package assets, addressing deeply nested output paths that can exceed the traditional MAX_PATH limit.
- Added a conservative texture-name fallback that normalizes spaces, underscores, hyphens, and punctuation after exact filename/stem matching fails. Exact matches remain highest priority; ambiguous normalized matches are left unresolved rather than guessed.
- Preserved the 1.3.61 base-material alias behavior.
- No changes to animation conversion or prefab reconstruction in this release.
