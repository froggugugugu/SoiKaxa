"""SoiKaxa case generator for Autodesk Fusion (v1.8.2).

Run inside Fusion (Scripts and Add-Ins, or the Fusion MCP "script" executor).
Rebuilds all bodies in the ACTIVE design from scratch:
  A_bottom_tub, B_bezel_lid, C_cord_base, D_clip_1..4
If the active design already contains these bodies, its timeline is cleared first.
Set EXPORT_DIR to export STL files after generation (None = no export).

Coordinates (mm): origin = Pi reference position on the case bottom (body centre is x +0.75).
  +X = USB/LAN side, -X = SD side, +Y = GPIO side, -Y = USB-C/HDMI side, +Z = up.
Fusion's API works in cm; every value below is mm and converted by V()/P().
"""
import adsk.core, adsk.fusion, math, os

EXPORT_DIR = None  # e.g. os.path.expanduser('~/Development/SoiKaxa/case/stl')

app = adsk.core.Application.get()
NEW = adsk.fusion.FeatureOperations.NewBodyFeatureOperation
JOIN = adsk.fusion.FeatureOperations.JoinFeatureOperation
CUT = adsk.fusion.FeatureOperations.CutFeatureOperation

# ---------------- parameters (mm) ----------------
PCB_BOT = 5.0        # Pi board underside (floor 2 + boss 3)
PI_T = 1.5           # Pi board thickness
GAP = 16.2           # measured: Pi board top -> LCD board underside
H_STACK = 24.6       # measured: Pi board underside -> LCD glass top
LCD_BOT = PCB_BOT + PI_T + GAP        # 22.7
GLASS_TOP = PCB_BOT + H_STACK         # 29.6
PLATE = 1.2                           # lid top plate
TOP = GLASS_TOP + PLATE               # 30.8
CLIP_TOP = LCD_BOT - 0.3              # 22.4 (0.5 pad on top compresses 0.2)
RIM_TOP = 26.5
ZP = 19.5                             # parting line (lid skirt overlaps the A rim below RIM_TOP)
GZ = 14.0                             # clip groove bottom (stopper)
WALL = 3.0
RIM_T = 1.6                           # A rim thickness
SK_GAP = 0.2                          # rim <-> lid skirt clearance
SK_T = WALL - RIM_T - SK_GAP          # lid skirt thickness 1.2
IXN, IXP, IY = -46.75, 48.25, 28.4    # inner box: x -46.75..48.25, y +-28.4 (95 x 56.8 = Pi 56 + 0.4 each side)
OXN, OXP, OY = IXN - WALL, IXP + WALL, IY + WALL     # outer 101 x 62.8
RXN, RXP, RY = IXN - RIM_T, IXP + RIM_T, IY + RIM_T  # A rim outer
SXN, SXP, SY = RXN - SK_GAP, RXP + SK_GAP, RY + SK_GAP  # lid skirt inner
R_IN = 2.0
R_RIM, R_SK, R_OUT = R_IN + RIM_T, R_IN + RIM_T + SK_GAP, R_IN + WALL
PX0 = -43.0                           # Pi board SD-side edge (SD card sticks out to -45.4)
PY0 = 0.0                             # Pi/LCD centred. -Y jacks (stick out 3.5) pass through the 3.0 wall
                                      # so L-shaped plugs reach them; Pi+LCD go in tilted, jacks first
HOLES = [(PX0 + 3.5, PY0 + 24.5), (PX0 + 3.5, PY0 - 24.5),
         (PX0 + 61.5, PY0 + 24.5), (PX0 + 61.5, PY0 - 24.5)]
USBC = PX0 + 11.2
HDMI = (PX0 + 26.0, PX0 + 39.5)
AUDIO = PX0 + 54.0                    # 3.5mm AV jack (Pi 4 drawing: 3.5+7.7 / +14.8 / +13.5 / +14.5)
CLIPS_Y = (-12.0, 22.0)               # -Y clip positions (+X one moved off the AV jack)
WIN = (PX0 + 3 - 0.75, PY0 - 25.55, PX0 + 85.42 - 7.4 + 0.75, PY0 + 25.55)
CX, HY, TXT_X = 43.5, 21.0, 46.25      # logo position
FONT = 'Avenir'                         # change to 'Orbitron' once installed
# lid screws: 4 corners, inserted from the BOTTOM into long pillars that hang down from the lid.
# Short screws work (M2.5 x 12, or x 10). Nothing shows on the top.
LID_SCREWS = [(-45.6, 25.9), (-45.6, -25.9), (47.6, 25.9), (47.6, -25.9)]   # y = IY - 2.5
SPLIT_Z = 8.0                         # lid pillar bottom = A column top
PILLAR_R = 2.3                        # lid pillar / A column radius (clears LCD, Pi board and USB jacks by 0.3)
CHANNEL_R = 2.5                       # clearance channel in the A wall/rim for the lid pillar (above SPLIT_Z)
CLEAR_R = 1.4                         # phi2.8 clearance through the A column
PED_R, PED_TOP = 3.5, 4.8             # wider column foot below the Pi board (z<5) for the counterbore
CB_R, CB_DEPTH = 2.6, 4.5             # bottom counterbore phi5.2 x 4.5 (screw head seat at z 4.5)
LID_PILOT_R = 1.1                     # phi2.2 pilot in the lid pillar (v1.8.2: 2.1 split the pillar when over-tightened)
LID_PILOT_DEPTH = 10.0                # from the pillar bottom (z 8 -> 18)
LOGO_DEPTH = 0.5                      # logo is debossed (lid prints top face down)
PORT_RECESS = 0.6                     # -Y outer face: shallow port panel so the jacks stand proud (~0.7)
PORT_PANEL = (-45.0, 17.0, 3.0, 13.5)  # x0, x1, z0, z1 of that panel
BASE_BOSS_H = 1.5                       # A boss for base screws (top z 3.5)
BASE_CB_DEPTH = 2.5                     # C counterbore depth (M2.5x8 tip stops at z 3.5)
POST_R = 3.5                            # C screw post radius (counterbore r2.6 must stay inside)


def V(mm): return adsk.core.ValueInput.createByReal(mm / 10.0)
def P(x, y, z=0.0): return adsk.core.Point3D.create(x / 10.0, y / 10.0, z / 10.0)


def plane(root, base, off):
    pl = root.constructionPlanes
    ci = pl.createInput(); ci.setByOffset(base, V(off))
    p = pl.add(ci); p.isLightBulbOn = False
    return p
def pZ(root, z): return plane(root, root.xYConstructionPlane, z)
def pX(root, x): return plane(root, root.yZConstructionPlane, x)
def pY(root, y): return plane(root, root.xZConstructionPlane, y)
def ms(s, p): return s.modelToSketchSpace(p)


def corner(l1, l2):
    for a in (l1.startSketchPoint, l1.endSketchPoint):
        for b in (l2.startSketchPoint, l2.endSketchPoint):
            if a.geometry.distanceTo(b.geometry) < 1e-6:
                return a.geometry
    return None


def rect(s, p1, p2, r=0):
    ls = s.sketchCurves.sketchLines.addTwoPointRectangle(ms(s, p1), ms(s, p2))
    if r > 0:
        L = [ls.item(i) for i in range(4)]; pairs = []
        for i in range(4):
            for j in range(i + 1, 4):
                c = corner(L[i], L[j])
                if c: pairs.append((L[i], L[j], c))
        for l1, l2, c in pairs:
            s.sketchCurves.sketchArcs.addFillet(l1, c, l2, c, r / 10.0)


def circ(s, x, y, z, r):
    s.sketchCurves.sketchCircles.addByCenterRadius(ms(s, P(x, y, z)), r / 10.0)


def poly(s, pts):
    L = s.sketchCurves.sketchLines; q = [ms(s, p) for p in pts]
    ls = [L.addByTwoPoints(q[0], q[1])]
    for p in q[2:]:
        ls.append(L.addByTwoPoints(ls[-1].endSketchPoint, p))
    L.addByTwoPoints(ls[-1].endSketchPoint, ls[0].startSketchPoint)


def stadium(s, cx, cy, z, w, h):
    r = h / 2.0; A = s.sketchCurves.sketchArcs; L = s.sketchCurves.sketchLines
    a1 = A.addByCenterStartSweep(ms(s, P(cx + w / 2 - r, cy, z)), ms(s, P(cx + w / 2 - r, cy - r, z)), math.pi)
    a2 = A.addByCenterStartSweep(ms(s, P(cx - w / 2 + r, cy, z)), ms(s, P(cx - w / 2 + r, cy + r, z)), math.pi)
    L.addByTwoPoints(a1.endSketchPoint, a2.startSketchPoint)
    L.addByTwoPoints(a2.endSketchPoint, a1.startSketchPoint)


def profs(s):
    oc = adsk.core.ObjectCollection.create()
    for p in s.profiles: oc.add(p)
    return oc


def ext(root, pr, dist, op, bodies=None):
    E = root.features.extrudeFeatures; inp = E.createInput(pr, op)
    dr = (adsk.fusion.ExtentDirections.PositiveExtentDirection if dist > 0
          else adsk.fusion.ExtentDirections.NegativeExtentDirection)
    inp.setOneSideExtent(adsk.fusion.DistanceExtentDefinition.create(V(abs(dist))), dr)
    if bodies is not None: inp.participantBodies = bodies
    return E.add(inp)


def tap(root, pr, dist, op, deg, bodies=None):
    """Tapered extrude (used instead of chamfer features; some Fusion builds fail on chamfer/fillet).
    deg < 0 shrinks the profile along the extrude direction."""
    E = root.features.extrudeFeatures; inp = E.createInput(pr, op)
    dr = (adsk.fusion.ExtentDirections.PositiveExtentDirection if dist > 0
          else adsk.fusion.ExtentDirections.NegativeExtentDirection)
    inp.setOneSideExtent(adsk.fusion.DistanceExtentDefinition.create(V(abs(dist))), dr,
                         adsk.core.ValueInput.createByString('%g deg' % deg))
    if bodies is not None: inp.participantBodies = bodies
    return E.add(inp)


def sym(root, pr, dist, op, bodies=None):
    E = root.features.extrudeFeatures; inp = E.createInput(pr, op)
    inp.setSymmetricExtent(V(dist), True)
    if bodies is not None: inp.participantBodies = bodies
    return E.add(inp)


def SK(root, pl): return root.sketches.add(pl)


def hexpts(cx, cy, z, R):
    return [P(cx + R * math.cos(math.radians(90 + 60 * k)), cy + R * math.sin(math.radians(90 + 60 * k)), z)
            for k in range(6)]


def face_at_z(body, z, big=True):
    for f in body.faces:
        if (f.geometry.surfaceType == adsk.core.SurfaceTypes.PlaneSurfaceType
                and abs(f.pointOnFace.z - z / 10.0) < 1e-4 and (f.area > 10 or not big)):
            return f


def loop_edges(face, outer):
    oc = adsk.core.ObjectCollection.create()
    for lp in face.loops:
        if lp.isOuter == outer:
            for e in lp.edges: oc.add(e)
    return oc


def chamfer(root, edges, d):
    C = root.features.chamferFeatures
    ci = C.createInput2(); ci.chamferEdgeSets.addEqualDistanceChamferEdgeSet(edges, V(d), True)
    return C.add(ci)


def dt_y(cx, wy, sgn, mh, bh, depth, front):
    """Dovetail outline in plan. Wall inner face at y=wy, outward direction sgn."""
    return [(cx - mh, wy - sgn * front), (cx + mh, wy - sgn * front), (cx + mh, wy),
            (cx + bh, wy + sgn * depth), (cx - bh, wy + sgn * depth), (cx - mh, wy)]


def build(root):
    # ===== A: bottom tub =====
    s = SK(root, pZ(root, 0)); rect(s, P(OXN, -OY, 0), P(OXP, OY, 0), R_OUT)
    A = ext(root, profs(s), ZP, NEW).bodies.item(0); A.name = 'A_bottom_tub'
    s = SK(root, pZ(root, ZP)); rect(s, P(RXN, -RY, ZP), P(RXP, RY, ZP), R_RIM)
    ext(root, profs(s), RIM_TOP - ZP, JOIN, [A])
    s = SK(root, pZ(root, 2)); rect(s, P(IXN, -IY, 2), P(IXP, IY, 2), R_IN)
    ext(root, profs(s), RIM_TOP - 2 + 0.1, CUT, [A])
    s = SK(root, pZ(root, 2))                       # short screw columns (floor -> SPLIT_Z)
    for x, y in LID_SCREWS: circ(s, x, y, 2, PILLAR_R)
    ext(root, profs(s), SPLIT_Z - 2, JOIN, [A])
    s = SK(root, pZ(root, SPLIT_Z))                 # channels in the wall/rim for the lid pillars
    for x, y in LID_SCREWS: circ(s, x, y, SPLIT_Z, CHANNEL_R)
    ext(root, profs(s), RIM_TOP - SPLIT_Z + 0.1, CUT, [A])
    s = SK(root, pZ(root, 2))                       # wider foot for the counterbore
    for x, y in LID_SCREWS: circ(s, x, y, 2, PED_R)
    ext(root, profs(s), PED_TOP - 2, JOIN, [A])
    s = SK(root, pZ(root, 0))                       # clearance phi2.8 through the column
    for x, y in LID_SCREWS: circ(s, x, y, 0, CLEAR_R)
    ext(root, profs(s), SPLIT_Z + 0.1, CUT, [A])
    s = SK(root, pZ(root, 0))                       # head counterbore from the bottom
    for x, y in LID_SCREWS: circ(s, x, y, 0, CB_R)
    ext(root, profs(s), CB_DEPTH, CUT, [A])
    s = SK(root, pZ(root, 2))                       # Pi bosses
    for x, y in HOLES: circ(s, x, y, 2, 3)
    ext(root, profs(s), PCB_BOT - 2, JOIN, [A])
    s = SK(root, pZ(root, PCB_BOT))
    for x, y in HOLES: circ(s, x, y, PCB_BOT, 1.05)
    ext(root, profs(s), -4, CUT, [A])
    s = SK(root, pZ(root, 2))                       # base screw bosses
    for x in (-21, 21): circ(s, x, 0, 2, 2.5)
    ext(root, profs(s), BASE_BOSS_H, JOIN, [A])
    s = SK(root, pZ(root, 0))
    for x in (-21, 21): circ(s, x, 0, 0, 1.05)
    ext(root, profs(s), 4.5, CUT, [A])
    s = SK(root, pZ(root, 0))                       # floor slits 45 deg
    for k in range(4):
        x0 = -19 + k * 7.071
        poly(s, [P(x0, -7, 0), P(x0 + 2.828, -7, 0), P(x0 + 16.828, 7, 0), P(x0 + 14, 7, 0)])
    ext(root, profs(s), 2, CUT, [A])
    s = SK(root, pX(root, IXP + WALL / 2))          # +X end fins
    for z1 in (4, 8, 12, 16): rect(s, P(IXP + WALL / 2, -20, z1), P(IXP + WALL / 2, 20, z1 + 2))
    sym(root, profs(s), WALL + 1, CUT, [A])
    s = SK(root, pY(root, -IY - WALL / 2))          # -Y openings: USB-C + micro HDMI x2 + 3.5mm AV
    rect(s, P(USBC - 6.5, -IY - WALL / 2, 4.35), P(USBC + 6.5, -IY - WALL / 2, 11.85), 2)
    for hx in HDMI:
        rect(s, P(hx - 5.5, -IY - WALL / 2, 4.25), P(hx + 5.5, -IY - WALL / 2, 11.75), 2)
    rect(s, P(AUDIO - 4.5, -IY - WALL / 2, 4.35), P(AUDIO + 4.5, -IY - WALL / 2, 13.0), 2)
    sym(root, profs(s), WALL + 1, CUT, [A])
    s = SK(root, pY(root, -OY))                     # recessed port panel on the -Y outer face
    x0, x1, z0, z1 = PORT_PANEL
    rect(s, P(x0, -OY, z0), P(x1, -OY, z1), 1.5)
    sym(root, profs(s), 2 * PORT_RECESS, CUT, [A])
    s = SK(root, pZ(root, GZ))                      # dovetail grooves for clips
    for cx in CLIPS_Y: poly(s, [P(a, b, GZ) for a, b in dt_y(cx, -IY, -1, 1.5, 2.4, 1.8, 0.2)])
    for cy in (-12, 12): poly(s, [P(b, a, GZ) for a, b in dt_y(cy, IXN, -1, 1.5, 2.4, 1.8, 0.2)])
    ext(root, profs(s), RIM_TOP - GZ + 0.2, CUT, [A])

    # ===== B: bezel lid =====
    s = SK(root, pZ(root, ZP)); rect(s, P(OXN, -OY, ZP), P(OXP, OY, ZP), R_OUT)
    B = ext(root, profs(s), TOP - 1.0 - ZP, NEW).bodies.item(0); B.name = 'B_bezel_lid'
    s = SK(root, pZ(root, TOP - 1.0)); rect(s, P(OXN, -OY, TOP - 1.0), P(OXP, OY, TOP - 1.0), R_OUT)
    tap(root, profs(s), 1.0, JOIN, -45, [B])         # outer top edge C1
    s = SK(root, pZ(root, ZP)); rect(s, P(SXN, -SY, ZP), P(SXP, SY, ZP), R_SK)
    ext(root, profs(s), RIM_TOP - ZP, CUT, [B])
    s = SK(root, pZ(root, RIM_TOP)); rect(s, P(IXN, -IY, RIM_TOP), P(IXP, IY, RIM_TOP), R_IN)
    ext(root, profs(s), GLASS_TOP - RIM_TOP, CUT, [B])
    s = SK(root, pZ(root, GLASS_TOP)); rect(s, P(WIN[0], WIN[1], GLASS_TOP), P(WIN[2], WIN[3], GLASS_TOP), 1)
    ext(root, profs(s), PLATE, CUT, [B])
    s = SK(root, pZ(root, SPLIT_Z))                 # lid pillars hanging down to the A columns
    for x, y in LID_SCREWS: circ(s, x, y, SPLIT_Z, PILLAR_R)
    ext(root, profs(s), GLASS_TOP - SPLIT_Z, JOIN, [B])
    s = SK(root, pZ(root, RIM_TOP))                 # v1.8.2: fill the corner behind each pillar root (above the A rim)
    for x, y in LID_SCREWS:
        wx = IXN - 0.5 if x < 0 else IXP + 0.5; wy = (IY + 0.5) * (1 if y > 0 else -1)
        rect(s, P(x, y, RIM_TOP), P(wx, wy, RIM_TOP))
    ext(root, profs(s), GLASS_TOP - RIM_TOP, JOIN, [B])
    s = SK(root, pZ(root, TOP))                     # window top edge C0.8
    rect(s, P(WIN[0] - 0.8, WIN[1] - 0.8, TOP), P(WIN[2] + 0.8, WIN[3] + 0.8, TOP), 1.8)
    tap(root, profs(s), -0.8, CUT, -45, [B])
    s = SK(root, pZ(root, SPLIT_Z))                 # pilot phi2.2 in the lid pillars (top plate stays closed)
    for x, y in LID_SCREWS: circ(s, x, y, SPLIT_Z, LID_PILOT_R)
    ext(root, profs(s), LID_PILOT_DEPTH, CUT, [B])
    lp = pZ(root, TOP); lp.name = 'logo_plane'      # logo (deboss LOGO_DEPTH)
    s = SK(root, lp); poly(s, hexpts(CX, HY, TOP, 4.2)); ext(root, profs(s), -LOGO_DEPTH, CUT, [B])
    s = SK(root, lp); poly(s, hexpts(CX, HY, TOP, 3.3)); ext(root, profs(s), -LOGO_DEPTH, JOIN, [B])
    s = SK(root, lp); L = s.sketchCurves.sketchLines
    for dx, h in ((-1.6, 1.0), (0, 1.8), (1.6, 1.0)):
        L.addTwoPointRectangle(ms(s, P(CX + dx - 0.4, HY - h, TOP)), ms(s, P(CX + dx + 0.4, HY + h, TOP)))
    L.addTwoPointRectangle(ms(s, P(CX - 0.4, 12.6, TOP)), ms(s, P(CX + 0.4, 17.3, TOP)))
    circ(s, CX, -26.6, TOP, 1.1)
    ext(root, profs(s), -LOGO_DEPTH, CUT, [B])
    E = root.features.extrudeFeatures
    for txt, y0, y1 in (('SOI', -24.8, -11.5), ('KAXA', -11.0, 14.0)):
        s = SK(root, lp); s.name = 'logo_' + txt
        path = s.sketchCurves.sketchLines.addByTwoPoints(ms(s, P(TXT_X, y0, TOP)), ms(s, P(TXT_X, y1, TOP)))
        path.isConstruction = True
        ti = s.sketchTexts.createInput2(txt, 0.55)
        ti.setAsAlongPath(path, True, adsk.core.HorizontalAlignments.LeftHorizontalAlignment, 0)
        ti.fontName = FONT; ti.textStyle = adsk.fusion.TextStyles.TextStyleBold
        t = s.sketchTexts.add(ti)
        inp = E.createInput(t, CUT)
        inp.setOneSideExtent(adsk.fusion.DistanceExtentDefinition.create(V(LOGO_DEPTH)),
                             adsk.fusion.ExtentDirections.NegativeExtentDirection)
        inp.participantBodies = [B]; E.add(inp)

    # ===== C: cord base =====
    s = SK(root, pZ(root, -6)); rect(s, P(-40, -25, -6), P(40, 25, -6), 8)
    Cb = ext(root, profs(s), 1, NEW).bodies.item(0); Cb.name = 'C_cord_base'
    s = SK(root, pZ(root, -6)); rect(s, P(-40, -25, -6), P(40, 25, -6), 8)
    tap(root, profs(s), -1, JOIN, -45, [Cb])          # bottom outer edge C1
    s = SK(root, pZ(root, -5)); stadium(s, 0, 0, -5, 52, 22); ext(root, profs(s), 5, JOIN, [Cb])
    s = SK(root, pZ(root, -5)); stadium(s, 0, 0, -5, 48, 18); ext(root, profs(s), 5, CUT, [Cb])
    s = SK(root, pZ(root, -5))                      # screw posts (phi7: stays joined around the counterbore)
    for x in (-21, 21): circ(s, x, 0, -5, POST_R)
    ext(root, profs(s), 5, JOIN, [Cb])
    s = SK(root, pZ(root, -7))
    for x in (-21, 21): circ(s, x, 0, -7, 1.35)
    ext(root, profs(s), 7, CUT, [Cb])
    s = SK(root, pZ(root, -7))
    for x in (-21, 21): circ(s, x, 0, -7, 2.6)
    ext(root, profs(s), BASE_CB_DEPTH, CUT, [Cb])
    s = SK(root, pZ(root, -7))
    for k in range(3):
        x0 = -14.5 + k * 7.071
        poly(s, [P(x0, -6, -7), P(x0 + 2.828, -6, -7), P(x0 + 14.828, 6, -7), P(x0 + 12, 6, -7)])
    ext(root, profs(s), 2, CUT, [Cb])
    s = SK(root, pZ(root, -7)); s.name = 'C_cable_hook_L'      # L-shaped cable hooks
    poly(s, [P(x, y, -7) for x, y in ((-23.6, -25.6), (-20.4, -25.6), (-20.4, -21.4), (-15.0, -21.4), (-15.0, -17.8), (-23.6, -17.8))])
    poly(s, [P(x, y, -7) for x, y in ((23.6, 25.6), (20.4, 25.6), (20.4, 21.4), (15.0, 21.4), (15.0, 17.8), (23.6, 17.8))])
    ext(root, profs(s), 2, CUT, [Cb])
    s = SK(root, pZ(root, -7))
    for x in (-32, 32):
        for y in (-17, 17): circ(s, x, y, -7, 4.25)
    ext(root, profs(s), 1, CUT, [Cb])

    # ===== D: LCD support clips (dovetail) =====
    LCD_X0, LCD_Y0 = PX0, PY0 - 27.8
    n = 0
    for cx in CLIPS_Y:
        s = SK(root, pX(root, cx))
        poly(s, [P(cx, -IY, 19.2), P(cx, LCD_Y0 + 0.8, 20.7), P(cx, LCD_Y0 + 0.8, CLIP_TOP), P(cx, -IY, CLIP_TOP)])
        n += 1; b = sym(root, profs(s), 5, NEW).bodies.item(0); b.name = 'D_clip_%d' % n
        s = SK(root, pZ(root, GZ)); poly(s, [P(a, bb, GZ) for a, bb in dt_y(cx, -IY, -1, 1.3, 2.15, 1.7, 0.1)])
        ext(root, profs(s), CLIP_TOP - GZ, JOIN, [b])
    for cy in (-12, 12):
        s = SK(root, pY(root, cy))
        poly(s, [P(IXN, cy, 19.2), P(LCD_X0 + 1.0, cy, CLIP_TOP - 1.2), P(LCD_X0 + 1.0, cy, CLIP_TOP), P(IXN, cy, CLIP_TOP)])
        n += 1; b = sym(root, profs(s), 5, NEW).bodies.item(0); b.name = 'D_clip_%d' % n
        s = SK(root, pZ(root, GZ)); poly(s, [P(bb, a, GZ) for a, bb in dt_y(cy, IXN, -1, 1.3, 2.15, 1.7, 0.1)])
        ext(root, profs(s), CLIP_TOP - GZ, JOIN, [b])
    for sk in root.sketches: sk.isVisible = False


def run(_context):
    d = adsk.fusion.Design.cast(app.activeProduct); root = d.rootComponent
    if d.timeline.count:
        names = [b.name for b in root.bRepBodies]
        if 'A_bottom_tub' not in names:
            raise Exception('Active design is not a SoiKaxa case; open an empty design or the SoiKaxa one.')
        d.timeline.markerPosition = 0
        d.timeline.deleteAllAfterMarker()
    build(root)
    tl = d.timeline
    bad = [tl.item(i).name for i in range(tl.count)
           if tl.item(i).healthState != adsk.fusion.FeatureHealthStates.HealthyFeatureHealthState]
    print('unhealthy features:', bad)
    for b in root.bRepBodies:
        print(b.name, round(b.physicalProperties.volume * 1000, 1), 'mm3')
    if EXPORT_DIR:
        os.makedirs(EXPORT_DIR, exist_ok=True); em = d.exportManager
        for b in root.bRepBodies:
            o = em.createSTLExportOptions(b, os.path.join(EXPORT_DIR, b.name + '.stl'))
            o.meshRefinement = adsk.fusion.MeshRefinementSettings.MeshRefinementHigh
            em.execute(o)
        print('exported to', EXPORT_DIR)
