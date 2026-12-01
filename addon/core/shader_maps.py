# SPDX-License-Identifier: GPL-3.0-or-later
# UPKGBlend - Developed by N1GHTMAR3 | Version 1.3.62
#this code took 2 months to refine TwT

# UPKGBlend - maps Unity shader properties onto Principled BSDF / toon shader nodes.
# Best effort: Standard, MToon, VRChat Mobile/Quest, URP/HDRP, lilToon and Poiyomi
# (common on VRChat avatars and worlds) plus a generic fallback.

# --- Base / albedo texture property names ---------------------------------
BASE_TEX = (
    # Unity Standard / URP Lit / HDRP Lit
    "_MainTex", "_BaseMap", "_BaseColorMap", "_BaseTex", "_Albedo",
    # Generic / custom lit shaders
    "_MainTexture", "_BaseTexture", "_BaseColorTex", "_AlbedoMap",
    "_Diffuse", "_DiffuseMap", "_DiffuseTex", "_ColorMap", "_ColorTex",
    "_MainColorTex", "_PrimaryTex", "_PrimaryMap",
    # lilToon / Poiyomi / MToon secondary mains (only reached when the primary is missing)
    "_SubTex", "_Main2ndTex", "_Main3rdTex", "_MainTex2nd",
    # Serialized / imported fallbacks (some shaders or pre-exported materials
    # surface the texture under the m_TexEnvs inner name instead of the slot name)
    "m_Texture", "m_MainTex", "_Texture", "_Tex",
)

# Extra fallbacks for preview thumbnails when no "main" texture slot exists
PREVIEW_FALLBACK_TEX = (
    "m_SecondTex", "_SecondTex", "_SubTex",
    "_Main2ndTex", "_Main3rdTex",
    "_DensityTex", "_MatCapTex", "_RimTex", "_OutlineTex",
)

BASE_COLOR = (
    "_Color", "_BaseColor", "_MainColor", "_BaseColor1", "_AlbedoColor",
    "_DiffuseColor", "_TintColor", "_Tint", "m_Color",
)

NORMAL_TEX = (
    "_BumpMap", "_NormalMap", "_NormalTex", "_NormalTexture",
    "_BumpTexture", "m_NormalTex", "m_BumpMap",
)

METAL_TEX = (
    "_MetallicGlossMap", "_MetallicMap", "_MetallicGlossTex",
    "_MetalMap", "_MetalTex", "_MaskMap", "m_MetallicGlossMap",
)

EMISSION_TEX = (
    "_EmissionMap", "_EmissionTex", "_EmissionColorTex",
    "_EmissiveMap", "_EmissiveTex", "m_EmissionMap",
)

EMISSION_COLOR = (
    "_EmissionColor", "_EmissiveColor", "m_EmissionColor",
)

MATCAP_TEX = (
    "_MatCapTex", "_MatCap", "_SphereAdd", "_SphereMap", "_MatcapTex", "_MatcapMap",
)

MATCAP_COLOR = (
    "_MatCapColor", "_MatcapColor", "_SphereColor",
)

METAL_FLOAT = ("_Metallic", "_Metal")
SMOOTH_FLOAT = ("_Glossiness", "_Smoothness", "_Gloss", "_Glossyness")
BUMP_SCALE = ("_BumpScale", "_NormalScale")
CUTOFF = ("_Cutoff", "_AlphaCutoff")

# Toon shadow & rim properties (including MToon & VRChat Quest)
SHADOW_TEX = ("_ShadowTex", "_1stShadeMap", "_ShadeMap", "_ToonShadeTex")
SHADOW_COLOR = (
    "_ShadowColor", "_1stShadeColor", "_ShadeColor", "_ShadowTint",
    "_Color2", "_ShadowColor2",
)
RIM_COLOR = ("_RimColor", "_RimLightColor", "_RimTint")
RIM_POWER = ("_RimFresnelPower", "_RimPower", "_RimSharpness", "_RimLightingMix")
RIM_STRENGTH = ("_RimIntensity", "_RimStrength", "_RimLightIntensity")

# Family-specific primary texture overrides (checked before BASE_TEX)
FAMILY_BASE_TEX = {
    "LILTOON": ("_MainTex", "_BaseMap", "_Main2ndTex"),
    "POIYOMI": ("_MainTex", "_BaseMap", "_MainColorTex"),
    "MTOON": ("_MainTex", "_BaseMap"),
    "VRCHAT_QUEST": ("_MainTex", "_BaseMap"),
    "TOON": ("_MainTex", "_BaseMap", "_MainTex2nd"),
    "STANDARD": ("_MainTex", "_BaseMap"),
    "URP_HDRP": ("_BaseMap", "_BaseColorMap", "_MainTex"),
    "GENERIC": (),
}

# property that switches emission on for toon shaders (value 0 = off)
EMISSION_ENABLE = {
    "LILTOON": "_UseEmission",
    "POIYOMI": "_EnableEmission",
    "VRCHAT_QUEST": "_EmissionToggle",
}
SHADOW_ENABLE = {
    "LILTOON": "_UseShadow",
    "POIYOMI": "_EnableShadow",
    "VRCHAT_QUEST": "_ShadowToggle",
}
RIM_ENABLE = {
    "LILTOON": "_UseRim",
    "POIYOMI": "_EnableRim",
}

# Standard / HDRP keep smoothness in the alpha channel of the metallic/mask map
GLOSS_IN_ALPHA = {"STANDARD": True, "URP_HDRP": True, "GENERIC": True}


def first_key(d, keys):
    for k in keys:
        if k in d:
            return k
    return None


def detect_family(shader_name, md):
    name = (shader_name or "").lower()
    floats = md.get("floats", {})
    colors = md.get("colors", {})
    tex = md.get("tex", {})
    if "liltoon" in name or "_lilToonVersion" in floats:
        return "LILTOON"
    if "poiyomi" in name or "_ShaderOptimizerEnabled" in floats:
        return "POIYOMI"
    if "mtoon" in name or "_1stShadeMap" in tex or "_1stShadeColor" in colors:
        return "MTOON"
    if "vrchat/mobile" in name or "vrc/mobile" in name or "mobile/" in name and "toon" in name:
        return "VRCHAT_QUEST"
    if "hdrp/" in name or "universal render pipeline" in name or "urp/" in name or "_BaseMap" in tex:
        return "URP_HDRP"
    if "toon" in name or first_key(colors, SHADOW_COLOR) is not None:
        return "TOON"
    if name in ("standard", "") or "standard" in name:
        return "STANDARD"
    return "GENERIC"


def primary_tex_key(md, family=None, shader_name=None):
    """Return the most likely base / albedo texture key for md, family-aware.

    Tries the family-specific overrides first, then the generic BASE_TEX
    tuple.  Returns None when nothing sensible exists.
    """
    tex = md.get("tex", {})
    if family is None:
        family = detect_family(shader_name, md)
    for keyset in (FAMILY_BASE_TEX.get(family, ()), BASE_TEX):
        key = first_key(tex, keyset)
        if key is not None:
            return key
    return None


def preview_tex_key(md, shader_name=None):
    """Best-effort texture key for a thumbnail / picker preview.

    Falls back through PREVIEW_FALLBACK_TEX and finally to the first texture
    slot that carries a non-empty GUID, so the picker still shows *something*
    even for exotic shaders where no recognised main slot exists.
    """
    key = primary_tex_key(md, shader_name=shader_name)
    if key is not None:
        return key
    tex = md.get("tex", {})
    key = first_key(tex, PREVIEW_FALLBACK_TEX)
    if key is not None:
        return key
    for k, v in tex.items():
        if isinstance(v, dict) and v.get("guid"):
            return k
    return None


def alpha_mode(family, shader_name, md):
    """Return 'OPAQUE', 'CLIP' or 'BLEND'."""
    name = (shader_name or "").lower()
    f = md.get("floats", {})
    if family == "LILTOON":
        mode = int(f.get("_TransparentMode", -1))
        if mode == 1:
            return "CLIP"
        if mode >= 2:
            return "BLEND"
        if mode == 0:
            return "OPAQUE"
    elif family == "MTOON":
        if int(f.get("_BlendMode", 0)) == 1:
            return "CLIP"
        if int(f.get("_BlendMode", 0)) >= 2:
            return "BLEND"
        if "_Cutoff" in f and float(f["_Cutoff"]) > 0.0:
            return "CLIP"
    elif "_Mode" in f:  # Standard / Poiyomi
        mode = int(f["_Mode"])
        if mode == 1:
            return "CLIP"
        if mode >= 2:
            return "BLEND"
        return "OPAQUE"
    elif f.get("_Surface", 0) >= 1:  # URP / HDRP
        return "BLEND"
    elif f.get("_AlphaClip", 0) >= 1:
        return "CLIP"
    if "cutout" in name or "clip" in name:
        return "CLIP"
    if "transparent" in name or "fade" in name:
        return "BLEND"
    return "OPAQUE"