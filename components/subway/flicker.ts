// Flickering fluorescent fixtures over the baked station.
//
// The station's light is baked, so a lamp can't simply be dimmed. Instead (the layered
// light map idea from felixrieseberg.com/made-by-mechanical-means), the bake leaves each
// flickering fixture out of the main light map and writes what it alone adds into small maps
// of its own (public/subway/flicker/*.jpg, listed in flicker.json). Here those maps are added
// back on top of the baked atlas, scaled by a flicker curve, so the pool of light on the floor,
// wall and ceiling pulses with the tube. The tubes themselves (dark in the bake) are drawn here,
// with a soft halo, and follow the same curve.
import * as THREE from "three";

// Blender (Z up, track along +Y) to three (Y up), as in scene.ts
const b2t = (v: number[]) => new THREE.Vector3(v[0], v[2], -v[1]);

type Manifest = {
  fixtures: { id: string; level: string; pos: number[]; len: number }[];
  maps: { chunk: string; fixture: string; file: string }[];
};

// A fluorescent tube with a tired starter: steady most of the time with a faint hum, then
// every few seconds a burst of stutters (rapid off/on), sometimes a slow dip.
class Tube {
  private seed: number;
  private nextBurst: number;
  private burstEnd = -1;
  private stepAt = 0;
  private level = 1;
  constructor(seed: number, private calm: number) {
    this.seed = seed;
    this.nextBurst = 1.5 + this.rand() * calm;
  }
  private rand() {
    // mulberry32: the same flicker every visit, different per fixture
    let t = (this.seed += 0x6d2b79f5);
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  }
  value(t: number) {
    if (t >= this.nextBurst && this.burstEnd < 0) {
      this.burstEnd = t + 0.25 + this.rand() * 1.1;
      this.stepAt = t;
    }
    if (this.burstEnd > 0) {
      if (t >= this.burstEnd) {
        this.burstEnd = -1;
        this.level = 1;
        this.nextBurst = t + 2 + this.rand() * this.calm;
      } else if (t >= this.stepAt) {
        // each stutter holds for 30–140 ms; mostly off or dim, now and then a full flash
        const r = this.rand();
        this.level = r < 0.45 ? 0.04 : r < 0.75 ? 0.35 + this.rand() * 0.3 : 1;
        this.stepAt = t + 0.03 + this.rand() * 0.11;
      }
      return this.level;
    }
    // steady, with a faint 50/60 Hz-ish shimmer you feel more than see
    return 0.96 + 0.04 * Math.sin(t * 37.0 + this.seed * 0.001);
  }
}

const TUBE_DARK = new THREE.Color("#55534e");
const TUBE_LIT = new THREE.Color("#fff6e6");

export class Flicker {
  private tubes = new Map<string, Tube>();
  private uniforms = new Map<string, { value: number }[]>();
  private glows: { id: string; mats: THREE.MeshBasicMaterial[]; halo: THREE.SpriteMaterial }[] = [];
  private textures: THREE.Texture[] = [];
  private steady: boolean;

  private constructor(private group: THREE.Group) {
    this.steady = typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  }

  /** Reads flicker.json next to the station; returns null if this bake has no flicker layer. */
  static async load(base: string, station: THREE.Object3D, scene: THREE.Scene): Promise<Flicker | null> {
    let man: Manifest;
    try {
      const r = await fetch(base + "/flicker.json");
      if (!r.ok) return null;
      man = await r.json();
    } catch {
      return null;
    }
    const f = new Flicker(new THREE.Group());
    scene.add(f.group);
    man.fixtures.forEach((fx, i) => {
      // the mezzanine tube is more worn out than the platform one
      f.tubes.set(fx.id, new Tube(1013 + i * 7919, fx.level === "mezzanine" ? 4 : 7));
      f.uniforms.set(fx.id, []);
      f.addTube(fx);
    });

    // chunk name -> meshes (the glTF keeps the chunk name on the node and on its material)
    const byChunk = new Map<string, THREE.Mesh[]>();
    station.traverse((o) => {
      const m = o as THREE.Mesh;
      if (!m.isMesh) return;
      const keys = [m.name, m.parent?.name ?? "", (m.userData.baked as string) ?? ""];
      for (const k of keys) if (k) (byChunk.get(k) ?? byChunk.set(k, []).get(k)!).push(m);
    });
    const loader = new THREE.TextureLoader();
    const perMesh = new Map<THREE.Mesh, { tex: THREE.Texture; amt: { value: number } }[]>();
    await Promise.all(
      man.maps.map(async (mp) => {
        const meshes = byChunk.get(mp.chunk);
        if (!meshes?.length) return;
        const tex = await loader.loadAsync(base + "/flicker/" + mp.file);
        tex.colorSpace = THREE.SRGBColorSpace;
        tex.flipY = false; // same convention as glTF textures, so it lines up with the atlas
        f.textures.push(tex);
        const amt = { value: 1 };
        f.uniforms.get(mp.fixture)?.push(amt);
        for (const m of new Set(meshes)) (perMesh.get(m) ?? perMesh.set(m, []).get(m)!).push({ tex, amt });
      }),
    );
    for (const [m, layers] of perMesh) f.patch(m.material as THREE.MeshBasicMaterial, layers);
    return f;
  }

  /** Adds the flicker layers to a baked (unlit) material: color += map_i * amount_i, in linear light. */
  private patch(mat: THREE.MeshBasicMaterial, layers: { tex: THREE.Texture; amt: { value: number } }[]) {
    const n = Math.min(layers.length, 4);
    mat.onBeforeCompile = (sh) => {
      let decl = "";
      let add = "";
      for (let i = 0; i < n; i++) {
        sh.uniforms["flickMap" + i] = { value: layers[i].tex };
        sh.uniforms["flickAmt" + i] = layers[i].amt;
        decl += `uniform sampler2D flickMap${i};\nuniform float flickAmt${i};\n`;
        add += `diffuseColor.rgb += texture2D(flickMap${i}, vMapUv).rgb * flickAmt${i};\n`;
      }
      sh.fragmentShader = decl + sh.fragmentShader.replace("#include <map_fragment>", "#include <map_fragment>\n" + add);
    };
    mat.customProgramCacheKey = () => "flicker" + n;
    mat.needsUpdate = true;
  }

  /** The two glowing tubes and a soft halo under one fixture. */
  private addTube(fx: Manifest["fixtures"][number]) {
    const mats: THREE.MeshBasicMaterial[] = [];
    for (const dx of [-0.03, 0.03]) {
      const mat = new THREE.MeshBasicMaterial({ color: TUBE_LIT.clone(), toneMapped: false });
      const tube = new THREE.Mesh(new THREE.CylinderGeometry(0.017, 0.017, fx.len, 10), mat);
      tube.position.copy(b2t([fx.pos[0] + dx, fx.pos[1], fx.pos[2]]));
      tube.rotation.x = Math.PI / 2; // cylinder axis (three Y) onto the track (three -Z)
      this.group.add(tube);
      mats.push(mat);
    }
    // a soft glow around the tube: small round sprites along it, kept under the ceiling so the
    // depth test never cuts them off with a hard edge
    const halo = new THREE.SpriteMaterial({
      map: haloTexture(),
      color: new THREE.Color("#fff1d6"),
      blending: THREE.AdditiveBlending,
      transparent: true,
      depthWrite: false,
      opacity: 0.5,
    });
    for (const k of [-1 / 3, 0, 1 / 3]) {
      const s = new THREE.Sprite(halo);
      s.position.copy(b2t([fx.pos[0], fx.pos[1] + k * fx.len, fx.pos[2] - 0.04]));
      s.scale.set(0.45, 0.45, 1);
      this.group.add(s);
    }
    this.glows.push({ id: fx.id, mats, halo });
  }

  update(t: number) {
    for (const [id, tube] of this.tubes) {
      const v = this.steady ? 1 : tube.value(t);
      for (const u of this.uniforms.get(id) ?? []) u.value = v;
      const g = this.glows.find((x) => x.id === id);
      if (!g) continue;
      for (const m of g.mats) m.color.copy(TUBE_DARK).lerp(TUBE_LIT, Math.min(1, v * 1.1));
      g.halo.opacity = 0.5 * v * v;
    }
  }

  dispose() {
    this.group.traverse((o) => {
      const m = o as THREE.Mesh;
      m.geometry?.dispose();
      (m.material as THREE.Material | undefined)?.dispose();
    });
    this.group.removeFromParent();
    for (const t of this.textures) t.dispose();
  }
}

let halo: THREE.Texture | null = null;
function haloTexture() {
  if (halo) return halo;
  const c = document.createElement("canvas");
  c.width = c.height = 64;
  const g = c.getContext("2d")!;
  const r = g.createRadialGradient(32, 32, 0, 32, 32, 32);
  r.addColorStop(0, "rgba(255,255,255,0.9)");
  r.addColorStop(0.25, "rgba(255,255,255,0.35)");
  r.addColorStop(1, "rgba(255,255,255,0)");
  g.fillStyle = r;
  g.fillRect(0, 0, 64, 64);
  halo = new THREE.CanvasTexture(c);
  halo.colorSpace = THREE.SRGBColorSpace;
  return halo;
}
