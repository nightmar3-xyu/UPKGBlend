# UPKGBlend - builds Blender data (materials, hierarchy, lights, cameras, actions) from parsed Unity data.
#2026 UKPGBlend - ADDON DEVELOPED BY XYLON THE PROTOGEN - OFFICIAL V 1.3.55

import re
import bpy
from mathutils import Matrix, Quaternion, Vector

from . import shader_maps as sm
from . import unity_assets as ua

_SUFFIX = re.compile(r"\.\d{3}$")

LOOK_MODES = ('AUTO', 'TOON', 'PBR', 'UNLIT')


def base_name(name):
    return _SUFFIX.sub("", name)


_SEPARATORS = re.compile(r"[\s_\-]+")


def norm_name(name):
    """Name used to match model materials with .mat files: 'Body 1', 'body_1' and 'Body_1.001' are the same."""
    n = base_name(name)
    if n.endswith(" (Instance)"):
        n = n[:-len(" (Instance)")]
    return _SEPARATORS.sub("", n).lower()


def _bsdf_input(bsdf, *names):
    for n in names:
        inp = bsdf.inputs.get(n)
        if inp is not None:
            return inp
    return None


def set_material_look_mode(mat, mode):
    """Switch a UPKGBlend material's look mode between AUTO, TOON, PBR, and UNLIT."""
    if mat is None or not mat.use_nodes or mat.node_tree is None:
        return
    mode = (mode or "AUTO").upper()
    if mode not in LOOK_MODES:
        mode = "AUTO"

    nt = mat.node_tree
    nodes, links = nt.nodes, nt.links
    bsdf = next((n for n in nodes if n.type == 'BSDF_PRINCIPLED'), None)
    if bsdf is None:
        mat["upkg_look_mode"] = mode
        return

    base_col = _bsdf_input(bsdf, "Base Color")
    em_col = _bsdf_input(bsdf, "Emission Color")
    em_str = _bsdf_input(bsdf, "Emission Strength")
    rough_in = _bsdf_input(bsdf, "Roughness")

    sh_mix = nodes.get("UPKG_ShadowMix")
    rim_mix = nodes.get("UPKG_RimMix")
    unlit_mix = nodes.get("UPKG_UnlitMix")

    if unlit_mix is not None and base_col is not None:
        for lk in list(base_col.links):
            if lk.from_node == unlit_mix:
                links.remove(lk)
        orig_base_link = None
        for lk in list(links):
            if lk.to_node == unlit_mix and lk.to_socket == unlit_mix.inputs[6]:
                orig_base_link = lk.from_socket
                break
        if orig_base_link is not None:
            links.new(orig_base_link, base_col)
        else:
            base_col.default_value = tuple(mat.get("upkg_orig_base_col", (0.8, 0.8, 0.8, 1.0)))

    saved_em_str = float(mat.get("upkg_orig_em_strength", 0.0))
    saved_em_col = tuple(mat.get("upkg_orig_em_col", (0.0, 0.0, 0.0, 1.0)))
    if em_col is not None:
        for lk in list(em_col.links):
            if unlit_mix is not None and lk.from_node == unlit_mix:
                links.remove(lk)
        em_col.default_value = saved_em_col
    if em_str is not None:
        em_str.default_value = saved_em_str

    if mode in ("AUTO", "TOON"):
        if sh_mix is not None:
            sh_mix.mute = False
            if base_col is not None:
                links.new(sh_mix.outputs[2], base_col)
        if rim_mix is not None:
            rim_mix.mute = False
            if em_col is not None:
                links.new(rim_mix.outputs[2], em_col)
            if em_str is not None and em_str.default_value < 1.0:
                em_str.default_value = 1.0

    elif mode == "PBR":
        if sh_mix is not None:
            sh_mix.mute = True
            if base_col is not None and len(sh_mix.inputs[6].links) > 0:
                links.new(sh_mix.inputs[6].links[0].from_socket, base_col)
        if rim_mix is not None:
            rim_mix.mute = True
        if rough_in is not None and not rough_in.is_linked:
            saved_rough = mat.get("upkg_orig_roughness")
            if saved_rough is not None:
                rough_in.default_value = float(saved_rough)

    elif mode == "UNLIT":
        if sh_mix is not None:
            sh_mix.mute = True
        if rim_mix is not None:
            rim_mix.mute = True
        if rough_in is not None and not rough_in.is_linked:
            rough_in.default_value = 1.0
        if em_col is not None and em_str is not None:
            if unlit_mix is None:
                unlit_mix = nodes.new("ShaderNodeMix")
                unlit_mix.name = "UPKG_UnlitMix"
                unlit_mix.data_type = 'RGBA'
                unlit_mix.blend_type = 'MIX'
                unlit_mix.location = (bsdf.location.x - 220, bsdf.location.y - 260)
                unlit_mix.inputs["Factor"].default_value = 0.0
            src_socket = None
            if sh_mix is not None and len(sh_mix.inputs[6].links) > 0:
                src_socket = sh_mix.inputs[6].links[0].from_socket
            elif base_col is not None and len(base_col.links) > 0:
                src_socket = base_col.links[0].from_socket

            if src_socket is not None:
                links.new(src_socket, unlit_mix.inputs[6])
            else:
                unlit_mix.inputs[6].default_value = tuple(mat.get("upkg_orig_base_col", (1.0, 1.0, 1.0, 1.0)))

            if len(em_col.links) > 0:
                em_src = em_col.links[0].from_socket
                unlit_mix.inputs["Factor"].default_value = 0.0
                links.new(em_src, unlit_mix.inputs[7])
            else:
                unlit_mix.inputs["Factor"].default_value = 0.0
                unlit_mix.inputs[7].default_value = saved_em_col

            links.new(unlit_mix.outputs[2], em_col)
            em_str.default_value = 1.0

    mat["upkg_look_mode"] = mode


# ================================================================= materials
def build_material(md, get_image, shader_name):
    """Create a Principled BSDF material (with toon shadow/rim/matcap support) from a parsed Unity material."""
    mat = bpy.data.materials.new(md["name"])
    mat.use_nodes = True
    nt = mat.node_tree
    nodes, links = nt.nodes, nt.links
    bsdf = nodes.get("Principled BSDF") or nodes.new("ShaderNodeBsdfPrincipled")

    family = sm.detect_family(shader_name, md)
    amode = sm.alpha_mode(family, shader_name, md)
    tex, colors, floats = md["tex"], md["colors"], md["floats"]
    mat["upkg_shader"] = "%s (%s)" % (shader_name or "unknown", family)
    mat["upkg_shader_family"] = family
    mat["upkg_look_mode"] = "AUTO"

    def tex_node(prop, noncolor, x, y):
        t = tex.get(prop)
        img = get_image(t["guid"]) if t else None
        if img is None:
            return None
        n = nodes.new("ShaderNodeTexImage")
        n.image = img
        n.location = (x, y)
        if noncolor:
            img.colorspace_settings.name = "Non-Color"
        sc, off = t["scale"], t["offset"]
        if sc != (1.0, 1.0) or off != (0.0, 0.0):
            uv = nodes.new("ShaderNodeTexCoord")
            uv.location = (x - 500, y)
            mp = nodes.new("ShaderNodeMapping")
            mp.location = (x - 300, y)
            mp.inputs["Location"].default_value = (off[0], off[1], 0.0)
            mp.inputs["Scale"].default_value = (sc[0], sc[1], 1.0)
            links.new(uv.outputs["UV"], mp.inputs["Vector"])
            links.new(mp.outputs["Vector"], n.inputs["Vector"])
        return n

    # ---- base color / alpha
    ckey = sm.first_key(colors, sm.BASE_COLOR)
    col = colors.get(ckey, (1.0, 1.0, 1.0, 1.0)) if ckey else (1.0, 1.0, 1.0, 1.0)
    mat["upkg_orig_base_col"] = (col[0], col[1], col[2], 1.0)
    tkey = sm.primary_tex_key(md, family=family, shader_name=shader_name)
    base = tex_node(tkey, False, -900, 300) if tkey else None
    tinted = col[:3] != (1.0, 1.0, 1.0)
    if base is not None:
        base.image.alpha_mode = 'CHANNEL_PACKED'
        if tinted:
            mix = nodes.new("ShaderNodeMix")
            mix.data_type = 'RGBA'
            mix.blend_type = 'MULTIPLY'
            mix.location = (-400, 300)
            mix.inputs["Factor"].default_value = 1.0
            mix.inputs[7].default_value = (col[0], col[1], col[2], 1.0)
            links.new(base.outputs["Color"], mix.inputs[6])
            links.new(mix.outputs[2], bsdf.inputs["Base Color"])
            base_color_out = mix.outputs[2]
        else:
            links.new(base.outputs["Color"], bsdf.inputs["Base Color"])
            base_color_out = base.outputs["Color"]
    else:
        bsdf.inputs["Base Color"].default_value = (col[0], col[1], col[2], 1.0)
        base_color_out = None

    # ---- toon shadow tinting (softly blends shadow color into base color for EEVEE/Cycles preview)
    shadow_enable = sm.SHADOW_ENABLE.get(family)
    shadow_active = not (shadow_enable and floats.get(shadow_enable, 1.0) == 0.0)
    sckey = sm.first_key(colors, sm.SHADOW_COLOR)
    stkey = sm.first_key(tex, sm.SHADOW_TEX)
    if shadow_active and (sckey or stkey):
        sh_tex = tex_node(stkey, False, -900, 140) if stkey else None
        sh_col = colors.get(sckey, (0.7, 0.7, 0.85, 1.0)) if sckey else (0.7, 0.7, 0.85, 1.0)
        normal_n = nodes.new("ShaderNodeNewGeometry")
        normal_n.location = (-850, 520)
        dot_n = nodes.new("ShaderNodeVectorMath")
        dot_n.operation = 'DOT_PRODUCT'
        dot_n.location = (-660, 520)
        dot_n.inputs[1].default_value = (0.35, 0.25, 0.9)
        ramp = nodes.new("ShaderNodeValToRGB")
        ramp.location = (-480, 520)
        ramp.color_ramp.elements[0].position = 0.25
        ramp.color_ramp.elements[0].color = (0.45, 0.45, 0.45, 1.0)
        ramp.color_ramp.elements[1].position = 0.55
        ramp.color_ramp.elements[1].color = (0.0, 0.0, 0.0, 1.0)
        links.new(normal_n.outputs["Normal"], dot_n.inputs[0])
        links.new(dot_n.outputs["Value"], ramp.inputs["Fac"])

        sh_mix = nodes.new("ShaderNodeMix")
        sh_mix.name = "UPKG_ShadowMix"
        sh_mix.data_type = 'RGBA'
        sh_mix.blend_type = 'MULTIPLY'
        sh_mix.location = (-220, 320)
        links.new(ramp.outputs["Color"], sh_mix.inputs["Factor"])
        if base_color_out is not None:
            links.new(base_color_out, sh_mix.inputs[6])
        else:
            sh_mix.inputs[6].default_value = (col[0], col[1], col[2], 1.0)
        if sh_tex is not None:
            links.new(sh_tex.outputs["Color"], sh_mix.inputs[7])
        else:
            sh_mix.inputs[7].default_value = (sh_col[0], sh_col[1], sh_col[2], 1.0)
        links.new(sh_mix.outputs[2], bsdf.inputs["Base Color"])

    if amode != "OPAQUE":
        alpha_src = base.outputs["Alpha"] if base is not None else None
        if amode == "CLIP" and alpha_src is not None:
            cut = floats.get(sm.first_key(floats, sm.CUTOFF) or "", 0.5)
            th = nodes.new("ShaderNodeMath")
            th.operation = 'GREATER_THAN'
            th.location = (-400, 100)
            th.inputs[1].default_value = cut
            links.new(alpha_src, th.inputs[0])
            alpha_src = th.outputs[0]
        if alpha_src is not None:
            links.new(alpha_src, bsdf.inputs["Alpha"])
        else:
            bsdf.inputs["Alpha"].default_value = col[3]
        try:
            mat.surface_render_method = 'BLENDED' if amode == "BLEND" else 'DITHERED'
        except (AttributeError, TypeError):
            pass
        try:
            mat.blend_method = 'BLEND' if amode == "BLEND" else 'CLIP'
        except (AttributeError, TypeError):
            pass

    # ---- normal
    nkey = sm.first_key(tex, sm.NORMAL_TEX)
    ntex = tex_node(nkey, True, -900, -400) if nkey else None
    if ntex is not None:
        nm = nodes.new("ShaderNodeNormalMap")
        nm.location = (-400, -400)
        bk = sm.first_key(floats, sm.BUMP_SCALE)
        nm.inputs["Strength"].default_value = floats[bk] if bk else 1.0
        links.new(ntex.outputs["Color"], nm.inputs["Color"])
        links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])

    # ---- metallic / roughness
    mkey = sm.first_key(tex, sm.METAL_TEX)
    mtex = tex_node(mkey, True, -900, 0) if mkey else None
    mfk = sm.first_key(floats, sm.METAL_FLOAT)
    skey = sm.first_key(floats, sm.SMOOTH_FLOAT)
    smooth = floats[skey] if skey else 0.5
    if mtex is not None:
        mtex.image.alpha_mode = 'CHANNEL_PACKED'
        sep = nodes.new("ShaderNodeSeparateColor")
        sep.location = (-600, 0)
        links.new(mtex.outputs["Color"], sep.inputs["Color"])
        links.new(sep.outputs["Red"], bsdf.inputs["Metallic"])
        if sm.GLOSS_IN_ALPHA.get(family, False):
            inv = nodes.new("ShaderNodeMath")
            inv.operation = 'SUBTRACT'
            inv.location = (-400, 0)
            inv.inputs[0].default_value = 1.0
            links.new(mtex.outputs["Alpha"], inv.inputs[1])
            links.new(inv.outputs[0], bsdf.inputs["Roughness"])
        else:
            rough_val = 1.0 - smooth
            bsdf.inputs["Roughness"].default_value = rough_val
            mat["upkg_orig_roughness"] = rough_val
    else:
        bsdf.inputs["Metallic"].default_value = floats[mfk] if mfk else 0.0
        rough_val = 1.0 - smooth
        bsdf.inputs["Roughness"].default_value = rough_val
        mat["upkg_orig_roughness"] = rough_val

    # ---- emission + rim light + optional matcap
    enable = sm.EMISSION_ENABLE.get(family)
    em_on = not (enable and floats.get(enable, 1.0) == 0.0)
    ekey = sm.first_key(colors, sm.EMISSION_COLOR)
    ecol = colors.get(ekey, (0.0, 0.0, 0.0, 1.0)) if (em_on and ekey) else (0.0, 0.0, 0.0, 1.0)
    etkey = sm.first_key(tex, sm.EMISSION_TEX)
    etex = tex_node(etkey, False, -900, -800) if (em_on and etkey) else None

    rim_enable = sm.RIM_ENABLE.get(family)
    rim_on = not (rim_enable and floats.get(rim_enable, 1.0) == 0.0)
    rckey = sm.first_key(colors, sm.RIM_COLOR) if rim_on else None
    rcol = colors.get(rckey, (0.0, 0.0, 0.0, 1.0)) if rckey else (0.0, 0.0, 0.0, 1.0)

    mckey = sm.first_key(tex, sm.MATCAP_TEX)
    mctex = tex_node(mckey, False, -900, -1220) if mckey else None
    mcckey = sm.first_key(colors, sm.MATCAP_COLOR)
    mccol = colors.get(mcckey, (1.0, 1.0, 1.0, 1.0)) if mcckey else (1.0, 1.0, 1.0, 1.0)

    em_socket = bsdf.inputs.get("Emission Color")
    str_socket = bsdf.inputs.get("Emission Strength")
    mat["upkg_orig_em_col"] = (ecol[0], ecol[1], ecol[2], 1.0)
    mat["upkg_orig_em_strength"] = 0.0

    if em_socket is not None:
        has_em = etex is not None or any(ecol[:3])
        has_rim = rim_on and rckey is not None and any(rcol[:3])
        has_matcap = mctex is not None and family in ("LILTOON", "POIYOMI", "MTOON", "VRCHAT_QUEST", "TOON")

        current_em_col = (0.0, 0.0, 0.0, 1.0)
        if has_em and etex is not None:
            if ecol[:3] != (1.0, 1.0, 1.0) and any(ecol[:3]):
                mix = nodes.new("ShaderNodeMix")
                mix.data_type = 'RGBA'
                mix.blend_type = 'MULTIPLY'
                mix.location = (-400, -800)
                mix.inputs["Factor"].default_value = 1.0
                mix.inputs[7].default_value = (ecol[0], ecol[1], ecol[2], 1.0)
                links.new(etex.outputs["Color"], mix.inputs[6])
                links.new(mix.outputs[2], em_socket)
            else:
                links.new(etex.outputs["Color"], em_socket)
                current_em_col = (1.0, 1.0, 1.0, 1.0)
            if str_socket is not None:
                str_socket.default_value = 1.0
                mat["upkg_orig_em_strength"] = 1.0
        elif has_em:
            em_socket.default_value = (ecol[0], ecol[1], ecol[2], 1.0)
            current_em_col = (ecol[0], ecol[1], ecol[2], 1.0)
            if str_socket is not None:
                str_socket.default_value = 1.0
                mat["upkg_orig_em_strength"] = 1.0

        if has_rim:
            lw = nodes.new("ShaderNodeLayerWeight")
            lw.location = (-700, -1040)
            rk = sm.first_key(floats, sm.RIM_POWER)
            lw.inputs["Blend"].default_value = max(0.05, min(0.95, 1.0 / max(1.0, floats.get(rk, 3.0))))
            sk = sm.first_key(floats, sm.RIM_STRENGTH)
            r_strength = floats.get(sk, 1.0) if sk else 1.0
            rim_mix = nodes.new("ShaderNodeMix")
            rim_mix.name = "UPKG_RimMix"
            rim_mix.data_type = 'RGBA'
            rim_mix.blend_type = 'ADD'
            rim_mix.location = (-220, -960)
            rim_mix.inputs["Factor"].default_value = max(0.0, min(2.0, r_strength))
            rim_mix.inputs[7].default_value = (rcol[0], rcol[1], rcol[2], 1.0)
            links.new(lw.outputs["Facing"], rim_mix.inputs[0])
            if has_em and etex is not None:
                rim_mix.inputs[6].default_value = (1.0, 1.0, 1.0, 1.0)
            else:
                rim_mix.inputs[6].default_value = current_em_col
            links.new(rim_mix.outputs[2], em_socket)
            if str_socket is not None and str_socket.default_value < 1.0:
                str_socket.default_value = 1.0
                mat["upkg_orig_em_strength"] = 1.0

        if has_matcap:
            mc_mix = nodes.new("ShaderNodeMix")
            mc_mix.name = "UPKG_MatCapMix"
            mc_mix.data_type = 'RGBA'
            mc_mix.blend_type = 'ADD'
            mc_mix.location = (-220, -1220)
            mc_mix.inputs["Factor"].default_value = 0.25
            mc_mix.inputs[6].default_value = (0.0, 0.0, 0.0, 1.0)
            if mccol[:3] != (1.0, 1.0, 1.0):
                mc_tint = nodes.new("ShaderNodeMix")
                mc_tint.data_type = 'RGBA'
                mc_tint.blend_type = 'MULTIPLY'
                mc_tint.location = (-500, -1220)
                mc_tint.inputs["Factor"].default_value = 1.0
                mc_tint.inputs[7].default_value = (mccol[0], mccol[1], mccol[2], 1.0)
                links.new(mctex.outputs["Color"], mc_tint.inputs[6])
                links.new(mc_tint.outputs[2], mc_mix.inputs[7])
            else:
                links.new(mctex.outputs["Color"], mc_mix.inputs[7])
            links.new(mc_mix.outputs[2], em_socket)
            if str_socket is not None and str_socket.default_value < 1.0:
                str_socket.default_value = 1.0
                mat["upkg_orig_em_strength"] = 1.0

    return mat


def remap_materials(objs, name_to_mat):
    """Replace placeholder materials on imported objects with converted Unity materials."""
    for o in objs:
        if o.type != 'MESH':
            continue
        for slot in o.material_slots:
            old = slot.material
            if old is None or "upkg_guid" in old:
                continue
            new = name_to_mat.get(old.name) or name_to_mat.get(base_name(old.name))
            if new is not None:
                slot.material = new
                if old.users == 0:
                    bpy.data.materials.remove(old)


# ================================================================== prefabs / scenes
def _create_light_obj(node, coll, prefab_name):
    ld = node["light"]
    kind = ld["kind"]
    ldata = bpy.data.lights.new(name=node["name"] or "Light", type=kind)
    ldata.color = ld["color"]
    intensity = float(ld.get("intensity", 1.0))
    if ld.get("is_hdrp"):
        scale_factor = 15.0 if kind in ("POINT", "SPOT", "AREA") else 1.5
    else:
        scale_factor = 100.0 if kind in ("POINT", "SPOT", "AREA") else 2.5
    ldata.energy = max(0.0, intensity * scale_factor)
    if kind == "SPOT":
        ldata.spot_size = ld["spot_angle"]
    obj = bpy.data.objects.new(name=node["name"] or "Light", object_data=ldata)
    obj.location = ua.u2b_pos(node["pos"])
    obj.rotation_mode = 'QUATERNION'
    obj.rotation_quaternion = ua.u2b_quat(node["rot"])
    obj.scale = ua.u2b_scale(node["scale"])
    obj["upkg_prefab"] = prefab_name
    coll.objects.link(obj)
    return obj


def _create_camera_obj(node, coll, prefab_name):
    cd = node["camera"]
    cdata = bpy.data.cameras.new(name=node["name"] or "Camera")
    cdata.lens_unit = 'FOV'
    cdata.angle = cd["fov"]
    cdata.clip_start = cd["clip_start"]
    cdata.clip_end = cd["clip_end"]
    obj = bpy.data.objects.new(name=node["name"] or "Camera", object_data=cdata)
    obj.location = ua.u2b_pos(node["pos"])
    obj.rotation_mode = 'QUATERNION'
    obj.rotation_quaternion = ua.u2b_quat(node["rot"])
    obj.scale = ua.u2b_scale(node["scale"])
    obj["upkg_prefab"] = prefab_name
    coll.objects.link(obj)
    return obj


def build_prefab(name, data, model_objs, mats, coll, log):
    """Best-effort hierarchy rebuild. model_objs: {fbx guid: [objects]}, mats: {mat guid: Material}.

    GameObjects that match an imported model object (by name) only get their materials assigned.
    Light and Camera components become Blender light/camera objects; other GameObjects become empties.
    Bone GameObjects are skipped.
    """
    by_guid = {}
    bone_names = set()
    for guid, objs in model_objs.items():
        d = by_guid.setdefault(guid, {})
        for o in objs:
            d.setdefault(base_name(o.name), o)
            if o.type == 'ARMATURE':
                bone_names.update(b.name for b in o.data.bones)

    created, is_new = {}, {}
    matched = lights_made = cams_made = 0
    for node in data["nodes"]:
        obj = by_guid.get(node["mesh_guid"], {}).get(node["name"]) if node["mesh_guid"] else None
        if obj is not None:
            created[node["id"]] = obj
            is_new[node["id"]] = False
            matched += 1
            if obj.type == 'MESH':
                for i, mg in enumerate(node["materials"]):
                    if mg in mats and i < len(obj.material_slots):
                        obj.material_slots[i].material = mats[mg]
        elif node["name"] in bone_names:
            continue
        elif node.get("light"):
            created[node["id"]] = _create_light_obj(node, coll, name)
            is_new[node["id"]] = True
            lights_made += 1
        elif node.get("camera"):
            created[node["id"]] = _create_camera_obj(node, coll, name)
            is_new[node["id"]] = True
            cams_made += 1
        else:
            e = bpy.data.objects.new(node["name"], None)
            e.empty_display_type = 'PLAIN_AXES'
            e.empty_display_size = 0.05
            e.location = ua.u2b_pos(node["pos"])
            e.rotation_mode = 'QUATERNION'
            e.rotation_quaternion = ua.u2b_quat(node["rot"])
            e.scale = ua.u2b_scale(node["scale"])
            e["upkg_prefab"] = name
            coll.objects.link(e)
            created[node["id"]] = e
            is_new[node["id"]] = True

    parent_of = {n["id"]: n["parent"] for n in data["nodes"]}
    for gid, obj in created.items():
        if not is_new[gid]:
            continue
        pid = parent_of.get(gid)
        guard = 0
        while pid and pid not in created and guard < 64:
            pid = parent_of.get(pid)
            guard += 1
        if pid and pid in created:
            obj.parent = created[pid]
    log("Prefab %s: %d nodes, %d matched, %d lights, %d cameras, %d empties"
        % (name, len(data["nodes"]), matched, lights_made, cams_made, sum(is_new.values())))


# ============================================================== animations
def _find_obj(path, objs_by_name):
    return objs_by_name.get(path.split("/")[-1]) if path else None


def _find_bone_target(path, armatures):
    """Return (armature_obj, bone_name) if path's leaf matches a bone in an imported armature."""
    if not path:
        return None
    leaf = base_name(path.split("/")[-1])
    for arm in armatures:
        if arm.type != 'ARMATURE' or arm.pose is None:
            continue
        for b in arm.data.bones:
            if base_name(b.name) == leaf and b.name in arm.pose.bones:
                return arm, b.name
    return None


def _bone_rest_local_matrix(bone):
    """Rest transform of a Bone in its parent bone's space (or armature space if root)."""
    if bone.parent is not None:
        return bone.parent.matrix_local.inverted() @ bone.matrix_local
    return bone.matrix_local.copy()


def _convert_bone_curve(pbone, dp, keys, fps):
    """Convert Unity transform curve keys into Blender pose-bone local space relative to rest pose."""
    bone = pbone.bone
    rest_mat = _bone_rest_local_matrix(bone)
    rest_rot_q = rest_mat.to_quaternion().normalized()
    rest_rot_inv = rest_rot_q.conjugated()
    rest_loc = rest_mat.to_translation()
    basis_rot_inv = pbone.rotation_quaternion.normalized().conjugated() if pbone.rotation_mode == 'QUATERNION' else Quaternion()

    out = []
    if dp == "rotation_quaternion":
        for t, qv in keys:
            q_conv = Quaternion(ua.u2b_quat(qv)).normalized()
            # Express target rotation delta relative to rest rotation in pose space
            q_pose = (rest_rot_inv @ q_conv) @ basis_rot_inv
            out.append((t * fps, (q_pose.w, q_pose.x, q_pose.y, q_pose.z)))
    elif dp == "location":
        for t, pv in keys:
            pos_b = Vector(ua.u2b_pos(pv))
            delta_local = rest_rot_inv @ (pos_b - rest_loc)
            out.append((t * fps, (delta_local.x, delta_local.y, delta_local.z)))
    else:
        for t, sv in keys:
            sc_b = ua.u2b_scale(sv)
            out.append((t * fps, sc_b))
    return out


def _keys(fc, points, interp='LINEAR'):
    fc.keyframe_points.add(len(points))
    for kp, (frame, value) in zip(fc.keyframe_points, points):
        kp.co = (frame, value)
        kp.interpolation = interp
    fc.update()


def build_clip(clip, all_objs, log):
    """Create Actions from a parsed .anim: blendshape curves, armature bone curves, and object transforms."""
    objs_by_name = {}
    armatures = []
    for o in all_objs:
        objs_by_name.setdefault(base_name(o.name), o)
        if o.type == 'ARMATURE':
            armatures.append(o)
    fps = clip["fps"]
    made = skipped = 0

    # blendshapes (Unity weights are 0-100, Blender 0-1)
    groups = {}
    for path, attr, keys in clip["floats"]:
        if attr.startswith("blendShape."):
            groups.setdefault(path, []).append((attr[len("blendShape."):], keys))
    for path, curves in groups.items():
        obj = _find_obj(path, objs_by_name)
        sk = obj.data.shape_keys if obj is not None and obj.type == 'MESH' else None
        if sk is None:
            skipped += len(curves)
            continue
        action = bpy.data.actions.new("%s|%s" % (clip["name"], obj.name))
        action.use_fake_user = True
        for kb_name, keys in curves:
            if kb_name not in sk.key_blocks:
                skipped += 1
                continue
            fc = action.fcurves.new('key_blocks["%s"].value' % kb_name, index=0, action_group=kb_name)
            _keys(fc, [(t * fps, v / 100.0) for t, v in keys])
            made += 1
        if sk.animation_data is None:
            sk.animation_data_create()
        if sk.animation_data.action is None:
            sk.animation_data.action = action

    # bone + object transforms
    per_obj = {}
    per_bone = {}
    for bucket, dp in (("pos", "location"), ("rot", "rotation_quaternion"), ("scale", "scale")):
        for path, keys in clip[bucket]:
            bone_hit = _find_bone_target(path, armatures)
            if bone_hit is not None:
                arm, bname = bone_hit
                per_bone.setdefault((arm, bname), []).append((dp, keys))
                continue
            obj = _find_obj(path, objs_by_name)
            if obj is None:
                skipped += 1
                continue
            per_obj.setdefault(obj, []).append((dp, keys))

    # Apply converted bone curves to armature Actions
    for (arm, bname), curves in per_bone.items():
        pbone = arm.pose.bones.get(bname)
        if pbone is None:
            skipped += len(curves)
            continue
        pbone.rotation_mode = 'QUATERNION'
        if arm.animation_data is None:
            arm.animation_data_create()
        action = arm.animation_data.action
        if action is None:
            action = bpy.data.actions.new("%s|%s" % (clip["name"], arm.name))
            action.use_fake_user = True
            arm.animation_data.action = action
        escaped_bname = bname.replace("\\", "\\\\").replace('"', '\\"')
        for dp, keys in curves:
            vals = _convert_bone_curve(pbone, dp, keys, fps)
            data_path = 'pose.bones["%s"].%s' % (escaped_bname, dp)
            for idx in range(len(vals[0][1])):
                fc = action.fcurves.new(data_path, index=idx, action_group=bname)
                _keys(fc, [(f, v[idx]) for f, v in vals])
            made += 1

    bone_names = set()
    for arm in armatures:
        bone_names.update(b.name for b in arm.data.bones)
    for obj, curves in per_obj.items():
        if obj.name in bone_names:
            skipped += len(curves)
            continue
        action = bpy.data.actions.new("%s|%s" % (clip["name"], obj.name))
        action.use_fake_user = True
        for dp, keys in curves:
            if dp == "location":
                vals = [(t * fps, ua.u2b_pos(v)) for t, v in keys]
            elif dp == "scale":
                vals = [(t * fps, ua.u2b_scale(v)) for t, v in keys]
            else:
                vals = [(t * fps, ua.u2b_quat(v)) for t, v in keys]
            for idx in range(len(vals[0][1])):
                fc = action.fcurves.new(dp, index=idx, action_group=dp.title())
                _keys(fc, [(f, v[idx]) for f, v in vals])
            made += 1
        obj.rotation_mode = 'QUATERNION'
    log("Clip %s: %d curves converted, %d skipped" % (clip["name"], made, skipped))