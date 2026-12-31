# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# Copyright (c) 2026 ed3n
"""Reusable shader node groups for CS2 charm materials.

* ``CS2 Charm Weapon``  csgo_weapon.vfx, used by almost every charm
* ``CS2 Charm Liquid``  csgo_simple_liquid.vfx (Butane Buddy)
* ``CS2 Charm UV``      UV transform (scale / offset / rotation) for the
                        detail texture and the glitter normal map
* ``CS2 Charm Glass``   F_OPAQUE_REFRACT: see-through, brightened case rim
                        and a glass reflection on top (Sticker Slab)

Groups take *texture samples* as inputs instead of containing Image Texture
nodes, so one group serves every charm. material.py creates the image
nodes and wires them in. Input names match library/shading.py.

csgo_weapon.vfx as implemented here (approximation, Valve does not
document the shader):

* tint, then color adjustments (contrast, brightness, hue rotation around
  the grey axis in degrees, saturation), both where the tint mask is white
  (no tint mask = everywhere)
* detail texture is multiplied in (default detail = 1x1 white), optionally
  only inside the tint mask
* ``g_tMetalness`` is packed: R roughness, G metalness, B effect mask;
  roughness gets brightness/contrast, metalness is remapped
* glitter: flake normal map (alpha = flake mask) makes view-dependent
  sparkles inside the effect mask (formula from the game shader)
* iridescence: F0 pulled toward a rainbow hue by N.V (as cs.weapon),
  pearlescent: hue rotation toward glancing angles (radians),
  both inside the effect mask
"""

import bpy

from .builder import GroupBuilder, principled, set_bsdf

# Bump when group contents change; outdated groups are renamed (existing
# materials keep working) and rebuilt.
GROUP_VERSION = 10
VERSION_KEY = "cs_charm_version"

WEAPON_GROUP = "CS2 Charm Weapon"
LIQUID_GROUP = "CS2 Charm Liquid"
UV_GROUP = "CS2 Charm UV"
GLASS_GROUP = "CS2 Charm Glass"

FLAT_NORMAL = (0.5, 0.5, 1.0, 1.0)
WHITE = (1.0, 1.0, 1.0, 1.0)


def _clamp01(b, color, y=0):
    return b.vmath("MINIMUM", b.vmath("MAXIMUM", color, (0.0, 0.0, 0.0), y=y), (1.0, 1.0, 1.0), y=y)


def _contrast(b, value, contrast, kind="FLOAT", x=None, y=0):
    """(value - 0.5) * contrast + 0.5 for floats or colors."""
    if kind == "FLOAT":
        return b.math("ADD", b.math("MULTIPLY", b.math("SUBTRACT", value, 0.5, x=x, y=y), contrast, x=x, y=y),
                      0.5, x=x, y=y)
    centered = b.vmath("SUBTRACT", value, (0.5, 0.5, 0.5), x=x, y=y)
    return b.vmath("ADD", b.vmath("SCALE", centered, scale=contrast, x=x, y=y), (0.5, 0.5, 0.5), x=x, y=y)


# ---------------------------------------------------------------------------
# UV helper
# ---------------------------------------------------------------------------

def _build_uv(tree):
    b = GroupBuilder(tree)
    uv = b.input("UV", "VECTOR", hide_value=True,
                 description="Texture coordinates (UV map of the charm)")
    sx = b.input("Scale X", default=1.0)
    sy = b.input("Scale Y", default=1.0)
    ox = b.input("Offset X", default=0.0)
    oy = b.input("Offset Y", default=0.0)
    rot = b.input("Rotation", default=0.0, description="Rotation around the UV center in degrees")
    out = b.output("Vector", "VECTOR")

    b.column(-900)
    centered = b.vmath("SUBTRACT", uv, (0.5, 0.5, 0.0))
    b.column(-650)
    rotate = b.node("ShaderNodeVectorRotate", rotation_type="Z_AXIS")
    b.set_or_link(rotate, "Vector", centered)
    b.set_or_link(rotate, "Angle", b.math("RADIANS", rot))
    b.column(-400)
    scaled = b.vmath("MULTIPLY", rotate.outputs[0], b.combine(sx, sy, 1.0))
    b.column(-150)
    shifted = b.vmath("ADD", scaled, b.combine(b.math("ADD", ox, 0.5), b.math("ADD", oy, 0.5), 0.0))
    b.link(shifted, out)


# ---------------------------------------------------------------------------
# csgo_weapon.vfx
# ---------------------------------------------------------------------------

LUMINANCE = (0.2125, 0.7154, 0.0721)


def _rotate_hue(b, col, angle, y):
    """Hue rotation of the game shaders: around the grey axis by angle (radians),
    blended in by saturation^0.125. Off at angle 0."""
    rotate = b.node("ShaderNodeVectorRotate", y=y, rotation_type="AXIS_ANGLE")
    b.set_or_link(rotate, "Vector", col)
    b.set_or_link(rotate, "Axis", (1.0, 1.0, 1.0))
    b.set_or_link(rotate, "Angle", angle)
    hsv = b.node("ShaderNodeSeparateColor", y=y + 200, mode="HSV")
    b.set_or_link(hsv, 0, col)
    off = b.math("LESS_THAN", b.math("ABSOLUTE", angle, y=y + 400), 1e-6, y=y + 400)
    fac = b.math("MAXIMUM", b.math("POWER", hsv.outputs[1], 0.125, y=y + 200), off, y=y + 200)
    return b.mix("RGBA", fac, b.vmath("DOT_PRODUCT", col, LUMINANCE, y=y + 200), rotate.outputs[0], y=y)


def _pearlescence(b, col, normal, scale, mask):
    """csgo_weapon pearlescence, same model as cs.weapon: the hue rotates by
    scale * (1 - N.V) * mask radians."""
    weight = b.node("ShaderNodeLayerWeight", y=500)
    b.set_or_link(weight, "Blend", 0.5)  # Facing = 1 - |N.V|
    b.link(normal, weight.inputs["Normal"])
    angle = b.math("MULTIPLY", b.math("MULTIPLY", weight.outputs["Facing"], scale, y=500), mask, y=500)
    return _rotate_hue(b, col, angle, y=500)


def _glitter(b, col, rough, metal, normal, sfx, flake_color, flake_mask, intensity, balance, spread):
    """csgo_weapon S_GLITTER, same model as cs.weapon (nodes/paint.py glitter):
    sin() of the view vector reflected on the flake normal gives sparkles
    where it exceeds a threshold, white or rainbow colored by balance and
    spread. The flakes also lower roughness, brighten dark albedo, raise
    metalness and bump the normal slightly.
    Returns (color, roughness, metalness, normal, sparkle color)."""
    def add(p, q):
        return b.math("ADD", p, q, y=-1300)

    def sub(p, q):
        return b.math("SUBTRACT", p, q, y=-1300)

    def mul(p, q):
        return b.math("MULTIPLY", p, q, y=-1300)

    def clamp0(p):
        return b.math("MAXIMUM", p, 0.0, y=-1300)

    def lerp(lo, hi):
        return b.mix("FLOAT", spread, lo, hi, y=-1500)

    def luminance(channels):
        return b.vmath("DOT_PRODUCT", b.combine(*channels, y=-1300), LUMINANCE, y=-1300)

    b.column(-850)
    amount = mul(sfx, b.math("MINIMUM", intensity, 1.0, y=-1300))
    # Unit normal map, blue rebuilt from red and green: Source2Viewer 21 leaves it empty.
    nx, ny, _nz = b.separate_color(flake_color, y=-1100)
    gx, gy = sub(mul(nx, 2.0), 1.0), sub(mul(ny, 2.0), 1.0)
    gz = b.math("SQRT", clamp0(sub(sub(1.0, mul(gx, gx)), mul(gy, gy))), y=-1300)
    flake_n = b.node("ShaderNodeNormalMap", y=-1100)
    b.link(b.combine(nx, ny, add(mul(gz, 0.5), 0.5), y=-1100), flake_n.inputs["Color"])
    flake = b.vmath("SCALE", flake_n.outputs[0], scale=gz, y=-1100)

    b.column(-700)
    view = b.node("ShaderNodeNewGeometry", y=-1500).outputs["Incoming"]
    n = b.vmath("NORMALIZE", b.vmath("ADD", normal, flake, y=-1100), y=-1100)
    reflected = b.vmath("REFLECT", view, n, y=-1100)
    s = [b.math("SINE", c, y=-1100) for c in
         b.separate(b.vmath("SCALE", reflected, scale=lerp(12.0, 5.6), y=-1100), y=-1100)]

    b.column(-550)
    threshold = lerp(0.99, 0.8)
    gain = b.math("DIVIDE", 1.0, sub(1.0, threshold), y=-1500)
    peaks = [mul(clamp0(sub(c, threshold)), gain) for c in s]
    white = b.math("POWER", luminance([clamp0(mul(c, -1.0)) for c in s]), 4.0, y=-1300)
    white = add(white, mul(luminance([b.math("SUBTRACT", 0.15, c, y=-1300, clamp=True) for c in s]),
                           clamp0(balance)))
    b.column(-400)
    negative = mul(gain, clamp0(mul(balance, -1.0)))
    exponent = lerp(4.0, 0.5)
    rainbow = mul(clamp0(sub(1.0, balance)), 4.0)
    channels = []
    for i in range(3):
        k = (i + 1) % 3
        shifted = add(peaks[k], mul(clamp0(sub(mul(s[k], -1.0), threshold)), negative))
        channels.append(add(white, mul(add(peaks[i], b.math("POWER", shifted, exponent, y=-1300)), rainbow)))

    b.column(-250)
    tint = b.vmath("NORMALIZE", b.vmath("MAXIMUM", col, (0.0003, 0.0003, 0.0003), y=-1300), y=-1300)
    tint = b.vmath("ADD", b.vmath("SCALE", tint, scale=1.007, y=-1300), (0.05, 0.05, 0.05), y=-1300)
    facing = clamp0(b.vmath("DOT_PRODUCT", view, normal, y=-1500))
    strength = mul(mul(flake_mask, facing), mul(intensity, sfx))
    sparkle = b.vmath("SCALE", b.vmath("MULTIPLY", b.combine(*channels, y=-1300), tint, y=-1300),
                      scale=strength, y=-1300)

    flakes = mul(mul(amount, flake_mask), b.math("ABSOLUTE", sub(1.0, gz), y=-1300))
    rough = mul(rough, sub(1.0, mul(flakes, 0.25)))
    metal = b.math("MAXIMUM", metal, mul(mul(flakes, 0.5), amount), y=-800)
    dark = b.map_range(b.vmath("DOT_PRODUCT", col, LUMINANCE, y=-1300), 0.0, 0.8, 1.0, 0.0, y=-1300,
                       interpolation="SMOOTHSTEP")
    col = b.vmath("SCALE", col, scale=add(1.0, mul(mul(flakes, 2.5), dark)), y=300)
    bumped = b.vmath("NORMALIZE", b.vmath("ADD", normal, b.vmath("SCALE", flake, scale=mul(amount, 0.04), y=-300),
                                          y=-300), y=-300)
    return col, rough, metal, bumped, sparkle


def _build_weapon(tree):
    b = GroupBuilder(tree)
    # Texture samples
    color = b.input("Color", "COLOR", default=(0.8, 0.8, 0.8, 1.0), description="g_tColor")
    normal = b.input("Normal Map", "COLOR", default=FLAT_NORMAL, description="g_tNormal (tangent space)")
    pack = b.input("Metal Pack", "COLOR", default=(0.5, 0.0, 0.0, 1.0),
                   description="g_tMetalness: R roughness, G metalness, B effect mask")
    ao = b.input("Ambient Occlusion", default=1.0, lo=0.0, hi=1.0, factor=True)
    tint = b.input("Tint Mask", default=1.0, lo=0.0, hi=1.0, factor=True,
                   description="Where color adjustments apply (1 without tint mask)")
    detail = b.input("Detail", "COLOR", default=WHITE, description="g_tDetail, multiplied into the color")
    glitter_n = b.input("Glitter Normal", "COLOR", default=FLAT_NORMAL, description="g_tGlitterNormal RGB")
    glitter_m = b.input("Glitter Mask", default=0.0, lo=0.0, hi=1.0, factor=True,
                        description="g_tGlitterNormal alpha")
    # Parameters
    hue = b.input("Hue Shift", default=0.0, lo=-3600.0, hi=3600.0, description="g_fHueShift in degrees")
    sat = b.input("Saturation", default=1.0, lo=0.0, hi=10.0, description="g_fSaturation")
    bright = b.input("Brightness", default=1.0, lo=0.0, hi=10.0, description="g_fBrightness")
    contrast = b.input("Contrast", default=1.0, lo=0.0, hi=10.0, description="g_fContrast")
    color_tint = b.input("Color Tint", "COLOR", default=WHITE, description="g_vColorTint")
    tint_amount = b.input("Tint Amount", default=1.0, lo=0.0, hi=1.0, factor=True, description="g_flModelTintAmount")
    detail_blend = b.input("Detail Blend", default=0.0, lo=0.0, hi=1.0, factor=True,
                           description="g_fDetailBlendFactor")
    detail_by_tint = b.input("Detail By Tint Mask", default=0.0, lo=0.0, hi=1.0, factor=True,
                             description="g_bMaskDetailTextureByTintMask")
    r_bright = b.input("Roughness Brightness", default=1.0, lo=0.0, hi=10.0,
                       description="g_fTextureRoughnessBrightness")
    r_contrast = b.input("Roughness Contrast", default=1.0, lo=0.0, hi=10.0,
                         description="g_fTextureRoughnessContrast")
    r_by_tint = b.input("Roughness By Tint Mask", default=0.0, lo=0.0, hi=1.0, factor=True,
                        description="g_bMaskRoughnessAdjustmentsByTintMask")
    m_min = b.input("Metal Min", default=0.0, lo=0.0, hi=1.0, description="g_vMetalnessRemapRange.x")
    m_max = b.input("Metal Max", default=1.0, lo=0.0, hi=1.0, description="g_vMetalnessRemapRange.y")
    g_int = b.input("Glitter Intensity", default=0.0, lo=0.0, hi=4.0, description="g_fGlitterIntensity")
    g_rainbow = b.input("Glitter Rainbow", default=0.0, lo=-4.0, hi=4.0,
                        description="g_fGlitterRainbowBalance: rainbow (-1) to white (1) sparkles")
    g_spread = b.input("Glitter Rainbow Spread", default=0.0, lo=0.0, hi=4.0,
                       description="g_fGlitterRainbowSpread: more and larger sparkles")
    irid = b.input("Iridescence", default=0.0, lo=0.0, hi=4.0, description="g_flIridescentStrength")
    irid_scale = b.input("Iridescence Scale", default=1.0, lo=0.0, hi=10.0, description="g_flIridescentScale")
    irid_hue = b.input("Iridescence Hue", default=0.5, lo=-4.0, hi=4.0, description="g_flIridescentHueShift")
    pearl = b.input("Pearlescent", default=0.0, lo=-360.0, hi=360.0,
                    description="g_flPearlescentScale: hue rotation in radians toward glancing angles")
    ao_strength = b.input("AO Strength", default=1.0, lo=0.0, hi=1.0, factor=True)
    n_strength = b.input("Normal Strength", default=1.0, lo=0.0, hi=10.0)
    out = b.output("BSDF")

    rough, metal, sfx = b.separate_color(pack, x=-950, y=-600)

    # -- color ---------------------------------------------------------------
    b.column(-900)
    # The game's order: the hue shift turns the tinted color (Disco MAC).
    # g_vColorTint colors only the tint mask (Sticker Slab: the label frame
    # in the sticker's rarity color); without a mask the whole charm.
    col = b.mix("RGBA", b.math("MULTIPLY", tint_amount, tint, y=150), color, color_tint, blend="MULTIPLY", y=300)
    detail_mask = b.math("MULTIPLY", detail_blend,
                         b.mix("FLOAT", detail_by_tint, 1.0, tint, y=100), y=100)
    col = b.mix("RGBA", detail_mask, col, detail, blend="MULTIPLY", y=300)
    b.column(-700)
    adjusted = b.vmath("SCALE", _contrast(b, col, contrast, kind="COLOR", y=300), scale=bright, y=300)
    adjusted = _rotate_hue(b, _clamp01(b, adjusted, y=300), b.math("RADIANS", hue, y=500), y=700)
    grey = b.vmath("DOT_PRODUCT", adjusted, LUMINANCE, y=300)
    grey = b.combine(grey, grey, grey, y=300)
    saturated = b.vmath("ADD", grey, b.vmath("SCALE", b.vmath("SUBTRACT", adjusted, grey, y=300), scale=sat, y=300),
                        y=300)
    b.column(-500)
    col = b.mix("RGBA", tint, col, _clamp01(b, saturated, y=300), y=300)
    b.column(-400)
    base_n = b.node("ShaderNodeNormalMap", y=-200)
    b.set_or_link(base_n, "Strength", n_strength)
    b.set_or_link(base_n, "Color", normal)
    b.column(-300)
    col = _pearlescence(b, col, base_n.outputs[0], pearl, sfx)
    col = b.mix("RGBA", ao_strength, col, ao, blend="MULTIPLY", y=300)

    # -- roughness / metalness -----------------------------------------------
    b.column(-700)
    r_adj = _contrast(b, b.math("MULTIPLY", rough, r_bright, y=-500), r_contrast, y=-500)
    r_mask = b.mix("FLOAT", r_by_tint, 1.0, tint, y=-700)
    b.column(-450)
    rough = b.math("MINIMUM", b.math("MAXIMUM", b.mix("FLOAT", r_mask, rough, r_adj, y=-500), 0.0, y=-500),
                   1.0, y=-500)
    metal = b.map_range(metal, 0.0, 1.0, m_min, m_max, y=-800)

    # -- normal and glitter ----------------------------------------------------
    b.column(-900)
    col, rough, metal, nrm, sparkle = _glitter(b, col, rough, metal, base_n.outputs[0], sfx, glitter_n, glitter_m,
                                               g_int, g_rainbow, g_spread)

    # -- iridescence -------------------------------------------------------------
    # Same model as cs.weapon (nodes/paint.py iridescence, checked against
    # in-game icons): F0 = mix(0.02, albedo, metal) moves toward the rainbow
    # hue fract(N.V * scale + hue shift) at equal luminance.
    b.column(-250)
    facing = b.node("ShaderNodeLayerWeight", y=-1500)
    b.set_or_link(facing, "Blend", 0.5)
    irid_amount = b.math("MULTIPLY", b.math("MINIMUM", irid, 1.0, y=-1600), sfx, y=-1600)
    ndotv = b.math("SUBTRACT", 1.0, facing.outputs["Facing"], y=-1700)
    hue_i = b.math("FRACT", b.math("ADD", b.math("MULTIPLY", ndotv, irid_scale, y=-1700), irid_hue, y=-1700),
                   y=-1700)
    rainbow = b.node("ShaderNodeCombineColor", y=-1800, mode="HSV")
    b.set_or_link(rainbow, 0, hue_i)
    b.set_or_link(rainbow, 1, 1.0)
    b.set_or_link(rainbow, 2, 1.0)
    b.column(-50)
    n_rgb = b.vmath("NORMALIZE", b.vmath("MAXIMUM", rainbow.outputs[0], (0.001, 0.001, 0.001), y=-1800), y=-1800)
    f0 = b.mix("RGBA", metal, (0.02, 0.02, 0.02, 1.0), col, y=-1600)
    lum = b.vmath("DOT_PRODUCT", f0, LUMINANCE, y=-1600)
    nlum = b.vmath("DOT_PRODUCT", n_rgb, LUMINANCE, y=-1800)
    b.column(150)
    k = b.math("MINIMUM", b.math("DIVIDE", lum, b.math("MAXIMUM", nlum, 1e-6, y=-1800), y=-1700),
               b.math("MULTIPLY", lum, 3.0, y=-1600), y=-1700)
    iri = b.mix("RGBA", irid_amount, f0, b.vmath("SCALE", n_rgb, scale=k, y=-1800), y=-1700)
    b.column(300)
    # Metals take F0 as base color (col + metal * (iri - f0) leaves charms
    # without iridescence untouched), dielectrics get it as specular tint.
    col = b.vmath("ADD", col, b.vmath("SCALE", b.vmath("SUBTRACT", iri, f0, y=-1600), scale=metal, y=-1600),
                  y=300)
    spec_tint = b.mix("RGBA", metal, b.vmath("SCALE", iri, scale=50.0, y=-1800), WHITE, y=-1700)

    bsdf = principled(b, x=500, y=0)
    set_bsdf(b, bsdf, Base_Color=col, Metallic=metal, Roughness=rough, Normal=nrm,
             Specular_Tint=spec_tint)
    # The sparkles light like extra diffuse albedo.
    diffuse = b.node("ShaderNodeBsdfDiffuse", x=500, y=-700)
    b.set_or_link(diffuse, "Color", sparkle)
    b.link(base_n.outputs[0], diffuse.inputs["Normal"])
    add = b.node("ShaderNodeAddShader", x=750, y=0)
    b.link(bsdf.outputs[0], add.inputs[0])
    b.link(diffuse.outputs[0], add.inputs[1])
    b.link(add.outputs[0], out)


# ---------------------------------------------------------------------------
# csgo_simple_liquid.vfx
# ---------------------------------------------------------------------------

def _build_liquid(tree):
    b = GroupBuilder(tree)
    color = b.input("Color", "COLOR", default=(0.6, 0.6, 0.6, 1.0), description="g_tColorA RGB: glass tint and print")
    print_alpha = b.input("Color Alpha", default=1.0, lo=0.0, hi=1.0, factor=True,
                          description="g_tColorA alpha: opaque part (1) or glass (0)")
    normal = b.input("Normal Map", "COLOR", default=FLAT_NORMAL, description="g_tNormalA")
    mask = b.input("Liquid Mask", default=1.0, lo=0.0, hi=1.0, factor=True,
                   description="g_tLiquidMask: where the glass holds liquid")
    center = b.input("Liquid Center", "VECTOR", default=(0.0, 0.0, -0.03),
                     description="Object-space point the liquid levels are measured from "
                                 "(g_flLiquidCenterOffset)")
    upright = b.input("Level Upright", "VECTOR", default=(-0.015, 0.0, 0.015),
                      description="Liquid height above the center when empty, half and full, "
                                  "charm hanging upright (g_vLiquidLevelUpwardsMinMidMax)")
    sideways = b.input("Level Sideways", "VECTOR", default=(-0.015, 0.0, 0.015),
                       description="Same for the charm lying on its side (g_vLiquidLevelSidewardsMinMidMax)")
    upside = b.input("Level Upside Down", "VECTOR", default=(-0.015, 0.0, 0.015),
                     description="Same for the charm upside down (g_vLiquidLevelDownwardsMinMidMax)")
    liquid = b.input("Liquid Color", "COLOR", default=(0.8, 0.08, 0.19, 1.0), description="g_vLiquidColor")
    hue = b.input("Liquid Hue Shift", default=0.0, lo=-3600.0, hi=3600.0,
                  description="g_flLiquidColorHueShift in degrees (pattern driven on Butane Buddy)")
    level = b.input("Fill Level", default=0.5, lo=0.0, hi=1.0, factor=True,
                    description="g_flLiquidLevelHeight (pattern driven on Butane Buddy)")
    l_bright = b.input("Liquid Brightness", default=1.0, lo=0.0, hi=10.0, description="g_flLiquidBrightness")
    l_rough = b.input("Liquid Roughness", default=0.1, lo=0.0, hi=1.0, factor=True,
                      description="g_flLiquidRoughness")
    l_emit = b.input("Liquid Emission", default=0.0, lo=0.0, hi=100.0, description="g_flLiquidEmissiveStrength")
    glow = b.input("Inner Glow", default=0.0, lo=0.0, hi=10.0, description="g_flLiquidInnerGlow")
    empty = b.input("Brighten Empty", default=0.2, lo=0.0, hi=10.0,
                    description="g_flBrightenEmptyArea: lightens and closes the empty glass")
    waterline = b.input("Waterline", default=0.8, lo=0.0, hi=10.0, description="g_flWaterLineStrength")
    m_min = b.input("Mask Min", default=0.0, lo=0.0, hi=1.0, description="g_flMaskMinimum")
    m_max = b.input("Mask Max", default=1.0, lo=0.0, hi=1.0, description="g_flMaskMaximum")
    color_tint = b.input("Color Tint", "COLOR", default=WHITE, description="g_vColorTint")
    glass_t = b.input("Glass Transparency", default=0.95, lo=0.0, hi=2.0,
                      description="g_flCubeRefractTransparency: how much the empty glass lets through")
    liquid_t = b.input("Liquid Transparency", default=1.0, lo=0.0, hi=2.0,
                       description="g_flCubeRefractLiquidTransparency: how much the liquid lets through")
    glass_rough = b.input("Glass Roughness", default=0.05, lo=0.0, hi=1.0, factor=True)
    body_rough = b.input("Body Roughness", default=0.3, lo=0.0, hi=1.0, factor=True)
    body_metal = b.input("Body Metallic", default=0.8, lo=0.0, hi=1.0, factor=True)
    n_strength = b.input("Normal Strength", default=1.0, lo=0.0, hi=10.0)
    out = b.output("BSDF")

    # World up in object space: the liquid surface stays level when the
    # charm tilts, swings or lies on something.
    b.column(-1500)
    up_t = b.node("ShaderNodeVectorTransform", y=-300, vector_type="VECTOR",
                  convert_from="WORLD", convert_to="OBJECT")
    # By name: Blender 5.3 added a "LightIndex" input in front of "Vector".
    up_t.inputs["Vector"].default_value = (0.0, 0.0, 1.0)
    coords = b.node("ShaderNodeTexCoord", y=-600)
    b.column(-1300)
    up = b.vmath("NORMALIZE", up_t.outputs["Vector"], y=-300)
    _ux, _uy, uz = b.separate(up, y=-100)

    # Level range for the current orientation: upright (uz = 1), on the
    # side (uz = 0) or upside down (uz = -1), blended in between.
    b.column(-1100)
    side_up = b.mix("VECTOR", b.math("MAXIMUM", uz, 0.0, y=0), sideways, upright, y=0)
    b.column(-900)
    rng = b.mix("VECTOR", b.math("MAXIMUM", b.math("MULTIPLY", uz, -1.0, y=-150), 0.0, y=-150),
                side_up, upside, y=0)
    lo, mid, hi = b.separate(rng, y=0)
    # Piecewise linear: 0 -> min, 0.5 -> mid, 1 -> max.
    b.column(-700)
    t1 = b.math("MULTIPLY", level, 2.0, y=-150, clamp=True)
    t2 = b.math("SUBTRACT", b.math("MULTIPLY", level, 2.0, y=-250), 1.0, y=-250, clamp=True)
    b.column(-500)
    height = b.math("ADD", b.math("ADD", lo, b.math("MULTIPLY", b.math("SUBTRACT", mid, lo, y=0), t1, y=0), y=0),
                    b.math("MULTIPLY", b.math("SUBTRACT", hi, mid, y=-200), t2, y=-200), y=-100)
    # Signed distance of the shaded point above the liquid surface.
    rel = b.vmath("SUBTRACT", coords.outputs["Object"], center, y=-400)
    b.column(-300)
    dist = b.math("SUBTRACT", b.vmath("DOT_PRODUCT", rel, up, y=-400), height, y=-300)
    edge = 0.0003
    filled = b.map_range(dist, edge, -edge, y=-300, interpolation="SMOOTHSTEP")
    window = b.map_range(mask, m_min, m_max, y=-500)
    b.column(-100)
    in_liquid = b.math("MULTIPLY", filled, window, y=-400)
    line = b.map_range(b.math("ABSOLUTE", dist, y=-600), 0.0006, 0.0, y=-600, interpolation="SMOOTHSTEP")
    line = b.math("MULTIPLY", b.math("MULTIPLY", line, waterline, y=-600), window, y=-600)

    # Colors: glass tint from the texture. Liquid as in the game: color times
    # brightness, darker at the surface line, then the hue rotation. Capped
    # at 1, a surface cannot reflect more light than it gets.
    b.column(-1100)
    tinted = b.mix("RGBA", 1.0, color, color_tint, blend="MULTIPLY", y=600)
    lit = b.math("MULTIPLY", l_bright, b.math("SUBTRACT", 1.0, line, y=150, clamp=True), y=250)
    liq = _rotate_hue(b, b.vmath("SCALE", liquid, scale=lit, y=350), b.math("RADIANS", hue, y=50), y=350)
    b.column(-800)
    liq = b.vmath("MAXIMUM", b.vmath("MINIMUM", liq, (1.0, 1.0, 1.0), y=350), (0.0, 0.0, 0.0), y=350)
    # Brighten Empty strengthens the glass color (red window -> salmon).
    empty_col = b.vmath("ADD", b.vmath("SCALE", tinted, scale=b.math("ADD", 1.0, b.math("MULTIPLY", empty, 0.6, y=500),
                                                                       y=500), y=500),
                        b.combine(*(b.math("MULTIPLY", empty, 0.05, y=450),) * 3, y=450), y=500)

    nmap = b.node("ShaderNodeNormalMap", x=-800, y=-800)
    b.set_or_link(nmap, "Strength", n_strength)
    b.set_or_link(nmap, "Color", normal)
    n_out = nmap.outputs[0]

    # Opaque parts (alpha 1): metal and paint.
    body = principled(b, x=200, y=900)
    set_bsdf(b, body, Base_Color=tinted, Metallic=body_metal, Roughness=body_rough, Normal=n_out)

    # Back faces (the far wall seen through the glass) get no extra
    # reflection layer.
    geo = b.node("ShaderNodeNewGeometry", x=-800, y=800)
    inner = geo.outputs["Backfacing"]

    # Empty glass: tinted see-through, closed and lightened by Brighten Empty.
    b.column(-300)
    empty_opacity = b.math("SUBTRACT", 1.0, b.math("SUBTRACT", glass_t, b.math("MULTIPLY", empty, 0.4, y=650),
                                                   y=650), y=650, clamp=True)
    see_glass = b.node("ShaderNodeBsdfTransparent", x=0, y=550)
    b.set_or_link(see_glass, "Color", b.mix("RGBA", 0.3, WHITE, empty_col, x=-200, y=600))
    glass_body = principled(b, x=0, y=450)
    set_bsdf(b, glass_body, Base_Color=empty_col, Roughness=glass_rough, Normal=n_out,
             Emission_Color=empty_col, Emission_Strength=b.math("MULTIPLY", empty, 0.3, x=-300, y=350))
    b.column(250)
    empty_sh = b.node("ShaderNodeMixShader", y=500)
    b.set_or_link(empty_sh, 0, empty_opacity)
    b.link(see_glass.outputs[0], empty_sh.inputs[1])
    b.link(glass_body.outputs[0], empty_sh.inputs[2])

    # Liquid: colored see-through plus a lit, slightly glossy body.
    b.column(-300)
    liquid_opacity = b.math("SUBTRACT", 1.0, b.math("MULTIPLY", liquid_t, 0.8, y=100), y=100, clamp=True)
    liquid_opacity = b.math("MAXIMUM", liquid_opacity, line, y=0)
    see_liquid = b.node("ShaderNodeBsdfTransparent", x=0, y=50)
    b.set_or_link(see_liquid, "Color", b.vmath("MINIMUM", liq, (1.0, 1.0, 1.0), x=-200, y=50))
    fluid = principled(b, x=0, y=-100)
    set_bsdf(b, fluid, Base_Color=liq, Roughness=l_rough, Normal=n_out, Emission_Color=liq,
             Emission_Strength=b.math("ADD", l_emit, b.math("MULTIPLY", glow, 2.0, x=-300, y=-200), x=-300, y=-200))
    b.column(250)
    liquid_sh = b.node("ShaderNodeMixShader", y=0)
    b.set_or_link(liquid_sh, 0, liquid_opacity)
    b.link(see_liquid.outputs[0], liquid_sh.inputs[1])
    b.link(fluid.outputs[0], liquid_sh.inputs[2])

    # Glass region: empty or liquid, with a glass reflection on top.
    b.column(450)
    interior = b.node("ShaderNodeMixShader", y=200)
    b.set_or_link(interior, 0, in_liquid)
    b.link(empty_sh.outputs[0], interior.inputs[1])
    b.link(liquid_sh.outputs[0], interior.inputs[2])
    fresnel = b.node("ShaderNodeFresnel", y=-100)
    b.set_or_link(fresnel, "IOR", 1.45)
    b.set_or_link(fresnel, "Normal", n_out)
    gloss = b.node("ShaderNodeBsdfGlossy", y=-300)
    b.set_or_link(gloss, "Roughness", glass_rough)
    b.set_or_link(gloss, "Normal", n_out)
    b.column(650)
    glass = b.node("ShaderNodeMixShader", y=200)
    b.set_or_link(glass, 0, b.math("MULTIPLY", fresnel.outputs[0], b.math("SUBTRACT", 1.0, inner, y=0), y=0))
    b.link(interior.outputs[0], glass.inputs[1])
    b.link(gloss.outputs[0], glass.inputs[2])

    b.column(850)
    final = b.node("ShaderNodeMixShader", y=400)
    b.set_or_link(final, 0, print_alpha)
    b.link(glass.outputs[0], final.inputs[1])
    b.link(body.outputs[0], final.inputs[2])
    b.link(final.outputs[0], out)


# ---------------------------------------------------------------------------
# F_OPAQUE_REFRACT
# ---------------------------------------------------------------------------

def _build_glass(tree):
    """Glass case on an opaque mesh. In CS2 the shader samples the screen
    behind the model where g_tOpaqueRefractMask is set, brightens it and
    lowers its contrast: the acrylic rim looks silvery and see-through.
    Here: transparent plus a milky, brightened layer inside the mask, and
    a glass reflection over the whole surface (the front glass)."""
    b = GroupBuilder(tree)
    surface = b.input("Shader", "SHADER", description="Opaque surface under the glass")
    mask = b.input("Refract Mask", default=0.0, lo=0.0, hi=1.0, factor=True,
                   description="g_tOpaqueRefractMask R: where the case is see-through")
    opacity = b.input("Opacity", default=0.9, lo=0.0, hi=1.0, factor=True,
                      description="g_flRefractOpacity: how much of the background shows through the rim")
    bright = b.input("Brightness", default=4.0, lo=0.0, hi=20.0,
                     description="g_flRefractBrightness: lightens what is seen through the rim")
    blur = b.input("Blur", default=0.35, lo=0.0, hi=1.0, factor=True,
                   description="g_flRefractBlur: frosting of the rim")
    gloss = b.input("Glass Reflection", default=1.0, lo=0.0, hi=2.0,
                    description="Strength of the reflection on the glass")
    out = b.output("Shader")

    # Rim: background through the acrylic, brightened (milky) and blurred.
    b.column(-600)
    see = b.node("ShaderNodeBsdfTransparent", y=300)
    milky_col = b.math("MINIMUM", b.math("MULTIPLY", bright, 0.22, y=100), 1.0, y=100)
    milky = principled(b, x=-350, y=100)
    set_bsdf(b, milky, Base_Color=b.combine(milky_col, milky_col, milky_col, x=-500, y=0),
             Roughness=blur, Specular_IOR_Level=0.5)
    b.column(-100)
    rim = b.node("ShaderNodeMixShader", y=250)
    b.set_or_link(rim, 0, b.math("SUBTRACT", 1.0, b.math("MULTIPLY", opacity, 0.7, x=-300, y=400), x=-200, y=400))
    b.link(see.outputs[0], rim.inputs[1])
    b.link(milky.outputs[0], rim.inputs[2])
    b.column(150)
    body = b.node("ShaderNodeMixShader", y=100)
    b.set_or_link(body, 0, mask)
    b.link(surface, body.inputs[1])
    b.link(rim.outputs[0], body.inputs[2])

    # Front glass: Fresnel reflection everywhere.
    fresnel = b.node("ShaderNodeFresnel", x=150, y=-200)
    b.set_or_link(fresnel, "IOR", 1.5)
    glossy = b.node("ShaderNodeBsdfGlossy", x=150, y=-400)
    b.set_or_link(glossy, "Roughness", 0.03)
    b.column(400)
    top = b.node("ShaderNodeMixShader", y=0)
    b.set_or_link(top, 0, b.math("MINIMUM", b.math("MULTIPLY", fresnel.outputs[0], gloss, x=350, y=-150), 1.0,
                                 x=400, y=-150))
    b.link(body.outputs[0], top.inputs[1])
    b.link(glossy.outputs[0], top.inputs[2])
    b.link(top.outputs[0], out)


_BUILDERS = {
    "UV": (UV_GROUP, _build_uv),
    "GLASS": (GLASS_GROUP, _build_glass),
    "WEAPON": (WEAPON_GROUP, _build_weapon),
    "LIQUID": (LIQUID_GROUP, _build_liquid),
}


def ensure_group(key):
    """Return the node group for ``key``, building or upgrading it if needed."""
    name, build = _BUILDERS[key]
    tree = bpy.data.node_groups.get(name)
    if tree is not None and tree.get(VERSION_KEY) == GROUP_VERSION:
        return tree
    old = tree
    if old is not None:
        old.name = f"{name} (v{old.get(VERSION_KEY, 0)})"
    tree = bpy.data.node_groups.new(name, "ShaderNodeTree")
    try:
        build(tree)
    except Exception:
        # A half-built group must not count as current: drop it, so the
        # next call builds again instead of using a broken group.
        bpy.data.node_groups.remove(tree)
        if old is not None:
            old.name = name
        raise
    # Stamp only after a complete build.
    tree[VERSION_KEY] = GROUP_VERSION
    return tree


def ensure_all():
    return [ensure_group(k) for k in _BUILDERS]
