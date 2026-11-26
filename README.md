# UPKGBlend

A Blender addon to instantly import model and texture data from a `.unitypackage` file directly into Blender!

UPKGBlend aims to simplify the process of transferring assets from Unity projects into Blender by automatically extracting, importing, and converting supported Unity assets into Blender-compatible data.

## Features

### Model & Texture Importing
- Import supported 3D model formats directly from `.unitypackage` archives.
- Supports ```FBX, OBJ, DAE, glTF, GLB``` models.
- Supports ```.png, .jpg/.jpeg, .tga, .bmp, .gif, .dds, .exr, .tif/.tiff, .hdr``` and many more!
- Automatically organizes imported assets into Blender collections.
- Optional automatic bone orientation and FBX animation importing.

### Material & Texture Conversion
- Converts Unity `.mat` files into Blender materials using Principled BSDF shader nodes.
- Automatically locates and links associated textures using Unity asset GUIDs.
- Supports base color, normal maps, metallic, roughness, transparency, emission and other shader properties.
- Attempts to automatically repair missing material and texture references.
- Includes support for shader-specific properties and toon-style shading features.

### Prefab & Scene Reconstruction
- Reconstructs Unity prefab hierarchies as Blender objects and collections.
- Restores object transforms, parent-child relationships and mesh references.
- Reconstructs supported lights and cameras.
- Supports best-effort reconstruction of Unity scenes (`.unity`).

### Animation Importing
- Reads Unity `.anim` animation clips.
- Converts supported position, rotation, scale and float animation curves into Blender animation actions. (experimental!)

### Asset Extraction
- Extracts audio and other unsupported or non-imported assets into an external export directory.
- Preserves the original Unity folder structure when exporting files.
- Retains PSD/PSB files as external assets instead of attempting to import them into Blender.

### Additional Features
- Drag-and-drop support for `.unitypackage` and `.mat` files.
- Asset selection interface for choosing individual models, prefabs, scenes, materials and textures.
- Material and texture thumbnail previews.
- Folder-based asset filtering.
- Standalone Unity `.mat` importing and material assignment.
- Import progress tracking and cancellation.
- Duplicate asset detection and optional skipping.
- Import logs and JSON manifests for tracking imported assets and unresolved references.

## Requirements

- Blender 4.2.0 or newer. (might bring it down to 4.0+ in the future :>)
- Unity `.unitypackage` archives containing supported asset data.

## Limitations

- Prefab and scene reconstruction is best-effort and does not reproduce every Unity component or feature.
- Unity materials are converted into Blender shader nodes; Unity shaders are not directly transferred.
- Animation clip conversion currently handles object transform and float curves, not bone animation reconstruction.
- Some asset formats cannot be imported directly into Blender and are instead extracted to the export directory.
- Missing assets or references to files outside the package may require manual correction.

In later versions, these limitations will be fixed!

## License

UPKGBlend is distributed under the GNU General Public License v3.0 or later (GPL-3.0-or-later).
