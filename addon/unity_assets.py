#2026 UKPGBlend - ADDON DEVELOPED BY XYLON THE PROTOGEN - OFFICIAL V 1.3.55

# UPKGBlend - parsers that turn Unity text assets into plain python data.
# Pure python (no bpy) so it can be tested outside Blender.

import math
import re
from .unity_yaml import parse_plain, parse_unity

STANDARD_SHADER_GUID = "0000000000000000f000000000000000"


# --------------------------------------------------------------- helpers
def read_text(path, limit=None):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read(limit) if limit else f.read()
    except OSError:
        return ""


def is_text_yaml(path):
    try:
        with open(path, "rb") as f:
            return f.read(5) == b"%YAML"
    except OSError:
        return False


def _ref_id(x):
    return str(x.get("fileID", 0)) if isinstance(x, dict) else "0"


def _ref_guid(x):
    return x.get("guid") if isinstance(x, dict) else None


def _f(v, default=0.0):
    return float(v) if isinstance(v, (int, float)) else default


def _v3(d, default=0.0):
    d = d if isinstance(d, dict) else {}
    return (_f(d.get("x"), default), _f(d.get("y"), default), _f(d.get("z"), default))


def _v4(d):
    d = d if isinstance(d, dict) else {}
    return (_f(d.get("x")), _f(d.get("y")), _f(d.get("z")), _f(d.get("w"), 1.0))


# Unity (left-handed, Y up) -> Blender (right-handed, Z up)
def u2b_pos(v):
    return (v[0], v[2], v[1])


def u2b_scale(v):
    return (v[0], v[2], v[1])


def u2b_quat(q):
    """Unity (x, y, z, w) -> Blender (w, x, y, z)."""
    return (q[3], -q[0], -q[2], -q[1])


def shader_name_from_file(path):
    m = re.search(r'Shader\s+"([^"]+)"', read_text(path, 4000))
    return m.group(1) if m else None


# -------------------------------------------------------------- materials
def _iter_props(lst):
    """Yield (name, value) from m_TexEnvs / m_Floats / m_Colors (new and old layouts)."""
    if isinstance(lst, dict):
        lst = lst.get("data") or []
    for item in lst or []:
        if not isinstance(item, dict):
            continue
        if "first" in item and "second" in item:  # Unity 4 style
            first = item["first"]
            name = first.get("name") if isinstance(first, dict) else first
            yield str(name), item["second"]
        else:
            for k, v in item.items():
                yield k, v


def parse_material(path):
    """Return a dict describing the material, or None if the file is not text YAML."""
    if not is_text_yaml(path):
        return None
    mat = None
    for d in parse_unity(read_text(path)):
        if d.type == "Material":
            mat = d.body
            break
    if mat is None:
        return None
    sp = mat.get("m_SavedProperties") or {}
    out = {
        "name": str(mat.get("m_Name") or "Material"),
        "shader_guid": _ref_guid(mat.get("m_Shader")),
        "keywords": str(mat.get("m_ShaderKeywords") or ""),
        "tex": {}, "colors": {}, "floats": {},
    }
    for name, v in _iter_props(sp.get("m_TexEnvs")):
        if not isinstance(v, dict):
            continue
        t = v.get("m_Texture") or {}
        guid = _ref_guid(t)
        if not guid or _ref_id(t) == "0":
            continue
        sc, off = v.get("m_Scale") or {}, v.get("m_Offset") or {}
        out["tex"][name] = {
            "guid": guid,
            "scale": (_f(sc.get("x"), 1.0), _f(sc.get("y"), 1.0)),
            "offset": (_f(off.get("x")), _f(off.get("y"))),
        }
    for name, v in _iter_props(sp.get("m_Floats")):
        if isinstance(v, (int, float)):
            out["floats"][name] = float(v)
    for name, v in _iter_props(sp.get("m_Colors")):
        if isinstance(v, dict):
            out["colors"][name] = (_f(v.get("r")), _f(v.get("g")), _f(v.get("b")), _f(v.get("a"), 1.0))
    return out


# ------------------------------------------------------------ model .meta
def parse_model_meta(path):
    """Return {material name in the model: material guid} from an .fbx.meta file."""
    d = parse_plain(read_text(path))
    imp = d.get("ModelImporter") or {}
    ext = imp.get("externalObjects")
    out = {}
    if isinstance(ext, list):
        for it in ext:
            if not isinstance(it, dict):
                continue
            first, second = it.get("first") or {}, it.get("second") or {}
            if "Material" in str(first.get("type", "")):
                name, guid = first.get("name"), _ref_guid(second)
                if name is not None and guid:
                    out[str(name)] = guid
    return out


# ---------------------------------------------------------------- prefabs / scenes
def _light_kind(raw_type):
    if isinstance(raw_type, str):
        low = raw_type.lower()
        if "spot" in low:
            return "SPOT"
        if "directional" in low or "sun" in low:
            return "SUN"
        if "area" in low or "rect" in low or "disc" in low:
            return "AREA"
        return "POINT"
    # Unity LightType enum: 0=Spot, 1=Directional, 2=Point, 3=Area, 4=Rectangle
    t = int(raw_type or 2)
    if t == 0:
        return "SPOT"
    if t == 1:
        return "SUN"
    if t in (3, 4):
        return "AREA"
    return "POINT"


def parse_prefab(path):
    """Parse a .prefab / .unity file into GameObject nodes plus Light and Camera entries."""
    if not is_text_yaml(path):
        return None
    docs = parse_unity(read_text(path))
    gos, transforms, mesh_of, mats_of, variants = {}, {}, {}, {}, []
    lights_of, cameras_of = {}, {}
    has_hd_light_data = False
    for d in docs:
        b = d.body if isinstance(d.body, dict) else {}
        t = d.type
        if t == "GameObject":
            gos[d.file_id] = str(b.get("m_Name", ""))
        elif t in ("Transform", "RectTransform"):
            transforms[d.file_id] = {
                "go": _ref_id(b.get("m_GameObject")),
                "father": _ref_id(b.get("m_Father")),
                "pos": _v3(b.get("m_LocalPosition")),
                "rot": _v4(b.get("m_LocalRotation")),
                "scale": _v3(b.get("m_LocalScale"), 1.0),
            }
        elif t == "MeshFilter":
            mesh_of[_ref_id(b.get("m_GameObject"))] = _ref_guid(b.get("m_Mesh"))
        elif t in ("MeshRenderer", "SkinnedMeshRenderer"):
            go = _ref_id(b.get("m_GameObject"))
            mats_of[go] = [_ref_guid(m) for m in (b.get("m_Materials") or [])]
            if t == "SkinnedMeshRenderer" and _ref_guid(b.get("m_Mesh")):
                mesh_of[go] = _ref_guid(b.get("m_Mesh"))
        elif t == "HDAdditionalLightData":
            has_hd_light_data = True
        elif t == "Light":
            go = _ref_id(b.get("m_GameObject"))
            col = b.get("m_Color") or {}
            lights_of[go] = {
                "kind": _light_kind(b.get("m_Type")),
                "color": (_f(col.get("r"), 1.0), _f(col.get("g"), 1.0), _f(col.get("b"), 1.0)),
                "intensity": _f(b.get("m_Intensity"), 1.0),
                "range": _f(b.get("m_Range"), 10.0),
                "spot_angle": math.radians(_f(b.get("m_SpotAngle"), 30.0)),
                "is_hdrp": has_hd_light_data,
            }
        elif t == "Camera":
            go = _ref_id(b.get("m_GameObject"))
            cameras_of[go] = {
                "fov": math.radians(_f(b.get("field of view") or b.get("m_FieldOfView"), 60.0)),
                "clip_start": max(0.001, _f(b.get("near clip plane") or b.get("m_NearClipPlane"), 0.3)),
                "clip_end": max(0.1, _f(b.get("far clip plane") or b.get("m_FarClipPlane"), 1000.0)),
            }
        elif t == "PrefabInstance":
            src = _ref_guid(b.get("m_SourcePrefab") or b.get("m_ParentPrefab"))
            if src:
                variants.append(src)
    go_of_transform = {tid: t["go"] for tid, t in transforms.items()}
    nodes = []
    for tid, t in transforms.items():
        go = t["go"]
        if go not in gos:
            continue
        nodes.append({
            "id": go, "name": gos[go],
            "parent": go_of_transform.get(t["father"]),
            "pos": t["pos"], "rot": t["rot"], "scale": t["scale"],
            "mesh_guid": mesh_of.get(go),
            "materials": mats_of.get(go, []),
            "light": lights_of.get(go),
            "camera": cameras_of.get(go),
        })
    return {"nodes": nodes, "variants": variants}


# ------------------------------------------------------------- animations
def _curve_keys(curve_holder, n):
    keys = []
    curve = (curve_holder or {}).get("curve") or {}
    for k in curve.get("m_Curve") or []:
        if not isinstance(k, dict):
            continue
        v = k.get("value")
        if n == 1:
            v = _f(v)
        elif n == 3:
            v = _v3(v)
        else:
            v = _v4(v)
        keys.append((_f(k.get("time")), v))
    return keys


def parse_anim(path):
    """Parse an .anim file into position / rotation / scale / float curves."""
    if not is_text_yaml(path):
        return None
    clip = None
    for d in parse_unity(read_text(path)):
        if d.type == "AnimationClip":
            clip = d.body
            break
    if clip is None:
        return None
    out = {"name": str(clip.get("m_Name") or "Clip"),
           "fps": _f(clip.get("m_SampleRate"), 60.0) or 60.0,
           "pos": [], "rot": [], "scale": [], "floats": []}
    for key, n, bucket in (("m_PositionCurves", 3, "pos"), ("m_RotationCurves", 4, "rot"),
                           ("m_ScaleCurves", 3, "scale")):
        for c in clip.get(key) or []:
            if isinstance(c, dict):
                keys = _curve_keys(c, n)
                if keys:
                    out[bucket].append((str(c.get("path", "")), keys))
    for c in clip.get("m_FloatCurves") or []:
        if isinstance(c, dict):
            keys = _curve_keys(c, 1)
            if keys:
                out["floats"].append((str(c.get("path", "")), str(c.get("attribute", "")), keys))
    return out