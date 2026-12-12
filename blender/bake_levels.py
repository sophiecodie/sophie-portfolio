"""Light bake for the dollhouse: one atlas per level and per 20 m slice.

bake.py slices the station along Y only, so the platform, the mezzanine and the street
would share atlases. This file also groups by level (taken from each object's height),
and it keeps the fourth wall (objects named fw_*) in its own chunks, named fourth_wall_*,
so the site can hide them. The passes and the denoise are the same as bake.py, and
bake.py itself is not changed. Its _prep and _uv helpers are reused as they are.
"""
import bpy, os, time
import numpy as np
from bake import _prep, _uv
from layout_dollhouse import DH_START, DH_END, MEZ_CEIL
from common import HERE

SLICE = 20.0


def level_of(z):
    if z < -0.8:
        return "ground"
    if z < 4.1:
        return "platform"
    if z < MEZ_CEIL - 0.02:
        return "mezzanine"
    return "street"


def _tag_signs():
    """Objects under a group named sign_* (wall maps, boards, hanging signs) get a chunk of their
    own, so their small lettering gets enough of the light map to stay sharp. Tagged before
    _prep, which drops the parents."""
    for o in bpy.context.scene.objects:
        p = o.parent
        while p is not None:
            if p.name.startswith("sign_"):
                o["sign_chunk"] = 1
                break
            p = p.parent


def _in_sign(o):
    return bool(o.get("sign_chunk"))


WALLS = {pre + w for pre in ("", "pf_", "mz_") for w in ("wall", "band", "trim", "trim2", "base")} | {"end_tile"}


def _is_wall(o):
    """Tile walls get one atlas per level and side, so the 4-1/4 in tiles stay crisp."""
    return o.name.replace("fw_", "").split(".")[0] in WALLS


def _is_edge(o):
    """The yellow tactile strips get small atlases of their own, so every dome stays sharp."""
    return o.name.replace("fw_", "").split(".")[0] == "edge"


def _chunks():
    """Group the scene's meshes into (fourth wall?, level, slice) chunks and join each one."""
    groups = {}
    for o in bpy.context.scene.objects:
        if o.type != "MESH":
            continue
        pts = [o.matrix_world @ v.co for v in o.data.vertices] or [o.location]
        ys = [p.y for p in pts]
        zs = [p.z for p in pts]
        yc = min(max((min(ys) + max(ys)) / 2, DH_START + 0.1), DH_END - 0.1)
        zc = (min(zs) + max(zs)) / 2
        k = 300 if _is_wall(o) else int((yc - DH_START) // SLICE) + (100 if _in_sign(o) else 0) + (200 if _is_edge(o) else 0)
        groups.setdefault((o.name.startswith("fw_"), level_of(zc), k), []).append(o)
    out = []
    for (fw, lvl, k), objs in sorted(groups.items()):
        bpy.ops.object.select_all(action="DESELECT")
        for o in objs:
            o.select_set(True)
        bpy.context.view_layer.objects.active = objs[0]
        bpy.ops.object.join()
        j = bpy.context.view_layer.objects.active
        j.name = ("fourth_wall" if fw else "main") + "_%s_%d" % (lvl, k) + ("_tile" if k >= 300 else "_edge" if k >= 200 else "")
        j.data.name = j.name   # so the glTF node and mesh carry the chunk name too
        # the fourth wall is only seen up close, so a smaller atlas is enough
        out.append((j, fw))
    return out


def bake_levels_and_export(path, res=2048, samples=96):
    sc = bpy.context.scene
    sc.render.engine = "CYCLES"
    sc.cycles.device = "CPU"
    sc.cycles.samples = samples
    sc.cycles.use_denoising = False
    sc.render.bake.margin = 6
    sc.render.bake.use_pass_direct = True
    sc.render.bake.use_pass_indirect = True
    _tag_signs()
    # the light map is diffuse only, so metals bake as matte paint (a metallic surface would bake black)
    for mt in bpy.data.materials:
        if mt.use_nodes:
            for nd in mt.node_tree.nodes:
                if nd.type == "BSDF_PRINCIPLED" and not nd.inputs["Metallic"].is_linked:
                    nd.inputs["Metallic"].default_value = 0.0
    _prep()
    chunks = _chunks()
    res_of = {}
    for o, fw in chunks:
        res_of[o.name] = res if "_tile" in o.name else res // 2 if (fw or "_edge" in o.name) else res
    tex_dir = os.path.join(HERE, "renders", "bake_dollhouse")
    os.makedirs(tex_dir, exist_ok=True)
    passes = {}
    t0 = time.time()
    for o, _ in chunks:
        _uv(o)
        r = res_of[o.name]
        for kind in ("color", "light", "glow"):
            passes[(o.name, kind)] = bpy.data.images.new("%s_%s" % (o.name, kind), r, r, alpha=False, float_buffer=True)
        # private material copies so each chunk bakes into its own atlas
        for i, mt in enumerate(list(o.data.materials)):
            mc = mt.copy()
            o.data.materials[i] = mc
            node = mc.node_tree.nodes.new("ShaderNodeTexImage")
            node.name = "BAKE"
    print("[bake] unwrapped %d chunks in %.0fs" % (len(chunks), time.time() - t0), flush=True)

    def run(kind, btype, filt, smp):
        for o, _ in chunks:
            for mt in o.data.materials:
                node = mt.node_tree.nodes["BAKE"]
                node.image = passes[(o.name, kind)]
                mt.node_tree.nodes.active = node
        bpy.ops.object.select_all(action="DESELECT")
        for o, _ in chunks:
            o.select_set(True)
        bpy.context.view_layer.objects.active = chunks[0][0]
        sc.cycles.samples = smp
        t = time.time()
        bpy.ops.object.bake(type=btype, pass_filter=filt, use_clear=True)
        print("[bake] %s pass in %.0fs" % (kind, time.time() - t), flush=True)

    # several samples per texel for the color pass, so thin grout lines and letters are
    # antialiased instead of hit-or-miss (one sample made the tile grid alias)
    run("color", "DIFFUSE", {"COLOR"}, int(os.environ.get("COLOR_SAMPLES", "16")))
    run("glow", "EMIT", set(), 4)
    # REUSE_LIGHT=1 keeps the light pass saved by the previous bake of the same geometry
    reuse = os.environ.get("REUSE_LIGHT") == "1" and all(
        os.path.exists(os.path.join(tex_dir, "%s_light.npy" % o.name)) for o, _ in chunks)
    from props import lighting
    flick = lighting.flicker_lights()
    for objs in flick.values():   # flickering fixtures are added back by the site (see below)
        for lo in objs:
            lo.hide_render = True
    if not reuse:
        run("light", "DIFFUSE", {"DIRECT", "INDIRECT"}, samples)
    flicker_lit = _bake_flicker(chunks, flick, res_of, passes, samples)

    def px(img, r):
        a = np.empty(r * r * 4, dtype=np.float32)
        img.pixels.foreach_get(a)
        return a.reshape(r, r, 4)[..., :3]

    def blur(a, r):
        k = np.exp(-0.5 * (np.arange(-3 * r, 3 * r + 1) / r) ** 2)
        k /= k.sum()
        for ax in (0, 1):
            a = np.apply_along_axis(lambda v: np.convolve(v, k, mode="same"), ax, a) if a.ndim == 2 else \
                np.stack([np.apply_along_axis(lambda v: np.convolve(v, k, mode="same"), ax, a[..., c]) for c in range(a.shape[-1])], -1)
        return a

    for o, _ in chunks:  # keep the raw passes so a later failure can't cost a re-bake
        r = res_of[o.name]
        for kind in (("color", "glow") if reuse else ("color", "light", "glow")):
            np.save(os.path.join(tex_dir, "%s_%s.npy" % (o.name, kind)), px(passes[(o.name, kind)], r).astype(np.float16))
    baked = {}
    for o, _ in chunks:
        r = res_of[o.name]
        col = px(passes[(o.name, "color")], r)
        lit = np.load(os.path.join(tex_dir, "%s_light.npy" % o.name)).astype(np.float32) if reuse \
            else px(passes[(o.name, "light")], r)
        glow = px(passes[(o.name, "glow")], r)
        mask = (col.max(-1) > 0.0005).astype(np.float32)
        # island-aware denoise: normalized blur so empty atlas space doesn't darken edges
        rad = max(1.0, r / 1024)
        lit_s = blur(lit * mask[..., None], rad) / np.maximum(blur(mask, rad), 1e-4)[..., None]
        out = np.clip(col * lit_s + glow, 0, 1)
        out = np.where(out <= 0.0031308, 12.92 * out, 1.055 * np.power(out, 1 / 2.4) - 0.055)  # linear -> sRGB
        img = bpy.data.images.new(o.name, r, r, alpha=False)
        rgba = np.concatenate([out, np.ones((r, r, 1))], -1).astype(np.float32)
        img.pixels.foreach_set(rgba.ravel())
        img.filepath_raw = os.path.join(tex_dir, o.name + ".png")
        img.file_format = "PNG"
        img.save()
        baked[o.name] = img
    print("[bake] combined atlases", flush=True)
    _write_flicker(chunks, flicker_lit, passes, res_of, px, blur, os.path.dirname(path), lighting)
    # one plain material per chunk that just shows its atlas
    for o, _ in chunks:
        m = bpy.data.materials.new(o.name + "_baked")
        m.use_nodes = True
        nt = m.node_tree
        p = nt.nodes["Principled BSDF"]
        t = nt.nodes.new("ShaderNodeTexImage")
        t.image = baked[o.name]
        nt.links.new(t.outputs["Color"], p.inputs["Base Color"])
        p.inputs["Roughness"].default_value = 1.0
        o.data.materials.clear()
        o.data.materials.append(m)
    bpy.ops.object.select_all(action="DESELECT")
    for o, _ in chunks:
        o.select_set(True)
    bpy.ops.export_scene.gltf(filepath=path, export_format="GLB", use_selection=True,
                              export_image_format="JPEG", export_jpeg_quality=86,
                              export_apply=True, export_texcoords=True, export_normals=False,
                              export_materials="EXPORT", export_yup=True)
    print("[bake] wrote", path, flush=True)


# ---------------------------------------------------------------- flickering fixtures
FLICKER_DIV = 4        # flicker maps are a quarter of the atlas size: the light is soft anyway
FLICKER_REACH = 9.0    # only chunks this close (m) to a flickering fixture get its map


def _near(o, f):
    bb = [o.matrix_world @ v.co for v in o.data.vertices]
    if not bb:
        return False
    lo = [min(p[i] for p in bb) for i in range(3)]
    hi = [max(p[i] for p in bb) for i in range(3)]
    q = (f["x"], f["y"], f["z"])
    d2 = sum(max(lo[i] - q[i], 0, q[i] - hi[i]) ** 2 for i in range(3))
    return d2 < FLICKER_REACH ** 2


def _bake_flicker(chunks, flick, res_of, passes, samples):
    """Bake each flickering fixture alone (no world, no other lights, no emission) into small
    maps on the chunks near it. Returns {(chunk name, fixture id): image}."""
    from props import lighting
    if not flick:
        return {}
    sc = bpy.context.scene
    fx = {f["id"]: f for f in lighting.FIXTURES}
    lights = [o for o in sc.objects if o.type == "LIGHT"]
    hidden = {o.name: o.hide_render for o in lights}
    world_bg = sc.world.node_tree.nodes["Background"].inputs[1]
    world_str = world_bg.default_value
    world_bg.default_value = 0.0
    emit = []
    for mt in bpy.data.materials:
        if mt.use_nodes:
            for nd in mt.node_tree.nodes:
                if nd.type == "BSDF_PRINCIPLED" and not nd.inputs["Emission Strength"].is_linked:
                    emit.append((nd, nd.inputs["Emission Strength"].default_value))
                    nd.inputs["Emission Strength"].default_value = 0.0
    out = {}
    for fid, objs in flick.items():
        f = fx[fid]
        near = [o for o, _ in chunks if _near(o, f)]
        if not near:
            continue
        for lo in lights:
            lo.hide_render = lo not in objs
        for o in near:
            r = max(128, res_of[o.name] // FLICKER_DIV)
            img = bpy.data.images.new("%s_fl_%s" % (o.name, fid), r, r, alpha=False, float_buffer=True)
            out[(o.name, fid)] = img
            for mt in o.data.materials:
                node = mt.node_tree.nodes["BAKE"]
                node.image = img
                mt.node_tree.nodes.active = node
        bpy.ops.object.select_all(action="DESELECT")
        for o in near:
            o.select_set(True)
        bpy.context.view_layer.objects.active = near[0]
        sc.cycles.samples = max(16, samples // 2)
        t = time.time()
        bpy.ops.object.bake(type="DIFFUSE", pass_filter={"DIRECT", "INDIRECT"}, use_clear=True)
        print("[bake] flicker %s on %d chunks in %.0fs" % (fid, len(near), time.time() - t), flush=True)
    for lo in lights:
        lo.hide_render = hidden[lo.name]
    world_bg.default_value = world_str
    for nd, v in emit:
        nd.inputs["Emission Strength"].default_value = v
    return out


def _write_flicker(chunks, flicker_lit, passes, res_of, px, blur, out_dir, lighting):
    """flicker/<chunk>__<fixture>.jpg = surface color x that fixture's light (sRGB), plus
    flicker.json: the fixtures (Blender coordinates) and which chunk gets which map."""
    import json
    fdir = os.path.join(out_dir, "flicker")
    os.makedirs(fdir, exist_ok=True)
    for fn in os.listdir(fdir):
        if fn.endswith(".jpg"):
            os.remove(os.path.join(fdir, fn))
    maps = []
    for (cname, fid), img in flicker_lit.items():
        r = img.size[0]
        R = res_of[cname]
        col = px(passes[(cname, "color")], R)
        k = R // r
        col = col.reshape(r, k, r, k, 3).mean(axis=(1, 3))     # color atlas down to the flicker size
        lit = px(img, r)
        mask = (col.max(-1) > 0.0005).astype(np.float32)
        lit = blur(lit * mask[..., None], 1.0) / np.maximum(blur(mask, 1.0), 1e-4)[..., None]
        out = np.clip(col * lit, 0, 1)
        if out.max() < 0.02:      # this fixture barely reaches the chunk
            continue
        out = np.where(out <= 0.0031308, 12.92 * out, 1.055 * np.power(out, 1 / 2.4) - 0.055)
        im = bpy.data.images.new("fl_" + cname, r, r, alpha=False)
        im.pixels.foreach_set(np.concatenate([out, np.ones((r, r, 1))], -1).astype(np.float32).ravel())
        fn = "%s__%s.jpg" % (cname, fid)
        im.filepath_raw = os.path.join(fdir, fn)
        im.file_format = "JPEG"
        bpy.context.scene.render.image_settings.quality = 85
        im.save()
        maps.append({"chunk": cname, "fixture": fid, "file": fn})
    fixtures = [{"id": f["id"], "level": f["level"], "pos": [f["x"], f["y"], f["z"]], "len": f["len"]}
                for f in lighting.FIXTURES if f["state"] == "flicker"]
    with open(os.path.join(out_dir, "flicker.json"), "w") as fp:
        json.dump({"fixtures": fixtures, "maps": maps}, fp, indent=1)
    print("[bake] wrote %d flicker maps" % len(maps), flush=True)
