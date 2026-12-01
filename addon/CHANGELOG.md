# Changelog

## 1.3.62

- Added Windows extended-length path handling for mirrored package assets, addressing deeply nested output paths that can exceed the traditional MAX_PATH limit.
- Added a conservative texture-name fallback that normalizes spaces, underscores, hyphens, and punctuation after exact filename/stem matching fails. Exact matches remain highest priority; ambiguous normalized matches are left unresolved rather than guessed.
- Preserved the 1.3.61 base-material alias behavior.
- No changes to animation conversion or prefab reconstruction in this release.
