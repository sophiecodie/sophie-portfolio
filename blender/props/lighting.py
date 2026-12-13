"""Lighting for the dollhouse (2026-12 lighting pass).

The station used to be lit by one continuous fluorescent strip per row, each with an area
light as long as the strip, plus a bright world. That gives an even wash with no shadows to
speak of, which is why every level read as flat. Real stations (and the Felix Rieseberg
room this site borrows its process from) look real because light comes from *places*: pools
under each fixture, falloff between them, a few mismatched tubes, and darker corners.

  fixture_row(...)   discrete 4 ft fixtures with gaps, instead of one long strip
  lights()           one small area light per working fixture, a dim world, per-level color
  FIXTURES           every fixture built, with its state ("on", "dead" or "flicker")

Flickering fixtures get no light in the main bake. bake_levels.py bakes each one into its own
small light map, and the site adds it back on top, scaled by a flicker curve (scene.ts), the
same layered-lightmap idea Felix uses for his desk lamp and TV. Their tubes are dark in the
bake too; the site draws a glowing tube over them that flickers in step.
"""
import math, random
from common import *
from props.train_util import Part, circle

FIX_LEN = 1.22        # a 4 ft fluorescent fixture
FIX_STEP = 3.3        # center to center, so about two meters of falloff between fixtures
FIX_ORIGIN = -4.0     # DH_START: fixtures sit on one grid along the whole level, not per segment

# a few fixtures misbehave, picked by hand so they land where people look
#   (level, x, y): flicker near the title sign and by the exit stairs, one dead tube mid-platform
FLICKER = {("platform", 2.0, 7.55), ("mezzanine", 2.5, 30.65)}
DEAD = {("platform", -2.0, 20.75), ("mezzanine", -2.5, 4.25)}

# light color per level: the platform is cooler fluorescent, the mezzanine older and warmer
LEVEL_COLOR = {"platform": (0.96, 0.97, 0.9), "mezzanine": (1.0, 0.8, 0.58)}
LEVEL_POWER = {"platform": 30.0, "mezzanine": 24.0}
WORLD_STRENGTH = 0.02

FIXTURES = []


def _tube_mats():
    return {
        "on": mat("fluorescent_tube", "#ffffff", 0.2, emit="#fff4e0", emit_str=9.0),
        "dead": mat("fluorescent_tube_dead", "#cfcdc6", 0.3),
        # dark in the bake: the site draws the lit tube over it
        "flicker": mat("fluorescent_tube_flicker", "#bdbbb4", 0.3),
    }


def fixture_row(M, x, y0, y1, ceil_z, level, drop=0.28, tubes=2):
    """Discrete open fluorescent fixtures along y0..y1 at x (replaces realism.fixture's strip)."""
    tm = _tube_mats()
    out = []
    k0 = math.ceil((y0 - FIX_ORIGIN - FIX_STEP / 2) / FIX_STEP - 1e-6)
    y = FIX_ORIGIN + FIX_STEP / 2 + k0 * FIX_STEP
    while y < y1 - 1e-6:
        key = (level, round(x, 2), round(y, 2))
        state = "flicker" if key in FLICKER else "dead" if key in DEAD else "on"
        p = Part("fixture")
        z = ceil_z - drop
        p.box((x, y, z), (0.13, FIX_LEN, 0.06), M["housing"])
        p.box((x, y, z - 0.035), (0.17, FIX_LEN, 0.012), M["housing"])
        for k in range(tubes):
            p.prism(circle(0.014, 10), "y", (x + (k - (tubes - 1) / 2) * 0.06, y, z - 0.06), FIX_LEN - 0.1, tm[state])
        for hy in (y - FIX_LEN / 2 + 0.15, y + FIX_LEN / 2 - 0.15):
            p.prism(circle(0.006, 6), "z", (x, hy, (ceil_z + z) / 2), drop, M["conduit"])
        out.append(p.obj("fixture"))
        FIXTURES.append({"id": "%s_%d_%d" % (level, round(x * 100), round(y * 100)), "level": level, "x": x, "y": y, "z": z - 0.06,
                         "len": FIX_LEN - 0.1, "state": state})
        y += FIX_STEP
    return out


def lights():
    """A dim world, then one downward area light (and a faint up-light on the ceiling) per fixture."""
    world((1, .95, .88), WORLD_STRENGTH)
    rnd = random.Random(7)
    for f in FIXTURES:
        if f["state"] == "dead":
            continue
        c = LEVEL_COLOR[f["level"]]
        # mismatched tubes: every so often one is a little greener or warmer than its neighbors
        r = rnd.random()
        if r < 0.12:
            c = (c[0] * 0.9, c[1], c[2] * 0.92)
        elif r < 0.22:
            c = (c[0], c[1] * 0.94, c[2] * 0.82)
        pw = LEVEL_POWER[f["level"]] * rnd.uniform(0.85, 1.1)
        name = "flicker_" + f["id"] if f["state"] == "flicker" else "fix"
        # the flicker light is a bit stronger, so its pulse reads
        if f["state"] == "flicker":
            pw *= 1.25
        area((f["x"], f["y"], f["z"] - 0.02), (0, 0, 0), 0.14, pw, c, sy=f["len"], name=name)
        # open fixtures throw some light up onto the ceiling right above them
        area((f["x"], f["y"], f["z"] + 0.1), (3.14159, 0, 0), 0.14, pw * 0.18, c, sy=f["len"], name=name + "_up")


def flicker_lights():
    """Blender light objects for each flickering fixture, by fixture id."""
    out = {}
    for o in bpy.data.objects:
        if o.type == "LIGHT" and o.name.startswith("flicker_"):
            fid = o.name[len("flicker_"):].split(".")[0].replace("_up", "")
            out.setdefault(fid, []).append(o)
    return out
