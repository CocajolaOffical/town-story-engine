"""Character animation (runs inside Blender): locomotion along paths + upper-body actions, baked to keyframes.

    a = Actor(armature_object, fps)
    a.place((x, y), facing=(dx, dy))           # or facing=degrees
    a.move([(x, y), (x, y), ...], t0, speed, gait="walk"|"march"|"run")
    a.act("talk", t0, t1)                      # also: point(at=), salute, throw(at=), shield_up, raise,
                                               #   cheer, look(at=), nod, sit, stand_up, kneel, stagger, idle
    a.bake(frames, ground=height_fn, step=2)

The pose at each moment = locomotion (or idle breathing) + every action active at that moment, each action
blended in and out over `blend` seconds, so actions can overlap ("walk" + "talk"). Bone angles are degrees
in the convention set up by generate_character.py:
    limbs  (x = swing: 0 hanging, 90 straight forward, 180 straight up;  y = turn toward the side: +right)
    torso, head  (x = bend forward, y = turn left, z = tilt)
`bake` keyframes every `step` frames, which keeps big crowds quick to set up.
"""
import math

import bpy
from mathutils import Vector

V = 0.062
SHOULDER = {"arm.L": Vector((-5.5 * V, 0, 19.5 * V)), "arm.R": Vector((5.5 * V, 0, 19.5 * V))}
HEAD_H = 24.5 * V
GAITS = {   # stride (m per step), leg swing, arm swing (deg), bounce (m), lean (deg)
    "walk": (0.72, 28, 22, 0.035, 3),
    "march": (0.78, 32, 14, 0.04, 4),
    "run": (1.25, 50, 45, 0.07, 12),
    "sneak": (0.5, 22, 10, 0.02, 14),
}


def _smooth(x):
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


def heading_angle(dx, dy):
    return math.atan2(-dx, dy)


def arm_angles(local_dir):
    """Swing/turn (deg) that make a hanging arm point along local_dir (x right, y forward, z up)."""
    d = Vector(local_dir).normalized()
    a = math.degrees(math.acos(max(-1, min(1, -d.z))))
    b = math.degrees(math.atan2(d.x, d.y)) if (abs(d.x) + abs(d.y)) > 1e-6 else 0.0
    return a, b


class Actor:
    def __init__(self, ob, fps, seed=0):
        self.ob = ob
        self.fps = fps
        self.path = []              # [(t, x, y)] key points of travel
        self.gait = []              # [(t0, t1, gait)]
        self.facing0 = 0.0
        self.pos0 = Vector((0, 0))
        self.actions = []           # [(name, t0, t1, opts)]
        self.face_keys = []         # [(t, angle)] explicit turns
        self.phase = (seed * 0.37) % 1.0
        self.seed = seed
        self.z_off = 0.0

    # ---------------------------------------------------------------- staging
    def place(self, pos, facing=0.0):
        self.pos0 = Vector(pos[:2])
        self.facing0 = self._angle(facing)
        return self

    def _angle(self, facing):
        if isinstance(facing, (list, tuple)):
            return heading_angle(facing[0], facing[1])
        return math.radians(facing)

    def face(self, t, facing):
        """Turn (over 0.4 s) to face a direction/angle at time t."""
        self.face_keys.append((t, self._angle(facing)))
        return self

    def face_point(self, t, point):
        p = self.position(t)
        return self.face(t, (point[0] - p.x, point[1] - p.y))

    def move(self, points, t0, speed=1.3, gait="walk"):
        """Travel through points at `speed` m/s starting at t0. Returns the arrival time."""
        t = t0
        if not self.path:
            self.path.append((0.0, self.pos0.x, self.pos0.y))
        prev = self.position(t0)
        if self.path[-1][0] < t0:
            self.path.append((t0, prev.x, prev.y))
        for p in points:
            d = (Vector(p[:2]) - prev).length
            t += d / max(0.05, speed)
            self.path.append((t, p[0], p[1]))
            prev = Vector(p[:2])
        self.gait.append((t0, t, gait))
        return t

    def act(self, name, t0, t1, blend=0.35, **o):
        self.actions.append((name, t0, t1, blend, o))
        return self

    # ---------------------------------------------------------------- evaluation
    def position(self, t):
        if not self.path:
            return Vector(self.pos0)
        if t <= self.path[0][0]:
            return Vector(self.path[0][1:])
        for (ta, xa, ya), (tb, xb, yb) in zip(self.path, self.path[1:]):
            if ta <= t <= tb:
                u = (t - ta) / max(1e-6, tb - ta)
                return Vector((xa + (xb - xa) * u, ya + (yb - ya) * u))
        return Vector(self.path[-1][1:])

    def velocity(self, t):
        a, b = self.position(t - 0.05), self.position(t + 0.05)
        return (b - a) / 0.1

    def moving_gait(self, t):
        for t0, t1, g in self.gait:
            if t0 <= t <= t1:
                return g
        return None

    def facing(self, t):
        v = self.velocity(t)
        ang = self.facing0
        if v.length > 0.2:
            ang = heading_angle(v.x, v.y)
        else:     # last direction of travel, if any
            for (ta, xa, ya), (tb, xb, yb) in zip(self.path, self.path[1:]):
                if tb <= t and (xb - xa or yb - ya):
                    ang = heading_angle(xb - xa, yb - ya)
        for tk, a in sorted(self.face_keys):
            if t >= tk:
                k = _smooth((t - tk) / 0.4)
                d = (a - ang + math.pi) % (2 * math.pi) - math.pi
                ang = ang + d * k
        return ang

    def local(self, t, world_point, frm=None):
        """A world point in this character's frame (x right, y forward, z up), seen from `frm` (local)."""
        p = self.position(t)
        ang = self.facing(t)
        d = Vector(world_point) - Vector((p.x, p.y, self.ground_z(t)))
        c, s = math.cos(-ang), math.sin(-ang)
        loc = Vector((d.x * c - d.y * s, d.x * s + d.y * c, d.z))
        if frm is not None:
            loc -= frm
        return loc

    def ground_z(self, t):
        return self._ground(*self.position(t)) if self._ground else 0.0

    _ground = None

    def pose(self, t):
        """{bone: [x, y, z] degrees}, root offset (x, y, z) metres."""
        P = {b: [0.0, 0.0, 0.0] for b in ("torso", "head", "arm.L", "arm.R", "leg.L", "leg.R")}
        root = [0.0, 0.0, 0.0]
        g = self.moving_gait(t)
        breath = math.sin(t * 1.7 + self.seed)
        P["torso"][0] += 1.0 * breath
        P["arm.L"][0] += 2.0 * breath
        P["arm.R"][0] -= 2.0 * breath
        P["arm.L"][1] -= 4
        P["arm.R"][1] += 4
        if g:
            stride, legA, armA, bob, lean = GAITS[g]
            dist = self._dist(t)
            ph = 2 * math.pi * (dist / (2 * stride) + self.phase)
            ramp = min(1.0, (t - min(t0 for t0, t1, gg in self.gait if t0 <= t <= t1)) / 0.3)
            s = math.sin(ph) * ramp
            P["leg.L"][0] += legA * s
            P["leg.R"][0] -= legA * s
            P["arm.L"][0] -= armA * s
            P["arm.R"][0] += armA * s
            P["torso"][0] += lean * ramp
            P["torso"][1] += 3 * math.sin(ph) * ramp
            root[2] += bob * abs(math.cos(ph)) * ramp
        for name, t0, t1, blend, o in self.actions:
            if t < t0 - 1e-6 or t > t1 + blend:
                continue
            w = _smooth((t - t0) / blend) * (1 - _smooth((t - t1) / blend))
            getattr(self, "_a_" + name)(P, root, t, t0, t1, w, o)
        return P, root

    def _dist(self, t):
        """Distance travelled by time t (the path is straight segments at constant speed)."""
        d = 0.0
        for (ta, xa, ya), (tb, xb, yb) in zip(self.path, self.path[1:]):
            seg = math.hypot(xb - xa, yb - ya)
            if t >= tb:
                d += seg
            elif t > ta:
                d += seg * (t - ta) / max(1e-6, tb - ta)
        return d

    # ---------------------------------------------------------------- actions (add weighted offsets)
    @staticmethod
    def _blend(P, bone, target, w, absolute=True):
        for i in range(3):
            if target[i] is None:
                continue
            P[bone][i] = P[bone][i] * (1 - w) + target[i] * w if absolute else P[bone][i] + target[i] * w

    def _a_idle(self, P, root, t, t0, t1, w, o):
        pass

    def _a_talk(self, P, root, t, t0, t1, w, o):
        k = o.get("intensity", 1.0)
        u = t - t0
        P["head"][0] += w * k * (4 * math.sin(u * 5.3) + 2 * math.sin(u * 8.1))
        P["head"][1] += w * k * 6 * math.sin(u * 1.3)
        arm = o.get("arm", "arm.R")
        g = 0.5 + 0.5 * math.sin(u * 2.1)
        self._blend(P, arm, [35 + 25 * g * k, 10 * math.sin(u * 1.7), None], w)
        P["torso"][1] += w * 3 * math.sin(u * 1.1)

    def _a_nod(self, P, root, t, t0, t1, w, o):
        P["head"][0] += w * 14 * max(0, math.sin((t - t0) * 7))

    def _a_look(self, P, root, t, t0, t1, w, o):
        loc = self.local(t, o["at"])
        yaw = math.degrees(math.atan2(-loc.x, loc.y))
        pitch = -math.degrees(math.atan2(loc.z - HEAD_H, max(0.3, loc.xy.length)))
        yaw = max(-70, min(70, yaw))
        P["head"][1] += w * yaw * 0.8
        P["torso"][1] += w * yaw * 0.2
        P["head"][0] += w * max(-25, min(25, pitch))

    def _a_point(self, P, root, t, t0, t1, w, o):
        arm = o.get("arm", "arm.R")
        loc = self.local(t, o["at"], SHOULDER[arm])
        a, b = arm_angles(loc)
        self._blend(P, arm, [a, b, 0], w)
        self._a_look(P, root, t, t0, t1, w * 0.8, o)

    def _a_salute(self, P, root, t, t0, t1, w, o):    # Roman-style raised right arm
        self._blend(P, "arm.R", [140, 12, 0], w)
        P["head"][0] -= 6 * w

    def _a_raise(self, P, root, t, t0, t1, w, o):     # lift what is held in the right hand high
        self._blend(P, "arm.R", [165, 5, 0], w)

    def _a_cheer(self, P, root, t, t0, t1, w, o):
        u = t - t0
        pump = 15 * math.sin(u * 7)
        self._blend(P, "arm.R", [160 + pump, 10, 0], w)
        self._blend(P, "arm.L", [160 - pump, -10, 0], w)
        P["head"][0] -= 12 * w

    def _a_throw(self, P, root, t, t0, t1, w, o):
        """Wind up (40%), release (20%), follow through: the right arm throws toward `at`."""
        u = (t - t0) / max(1e-3, t1 - t0)
        loc = self.local(t, o.get("at", (0, 20, 2)), SHOULDER["arm.R"])
        a_t, b_t = arm_angles(loc)
        if u < 0.4:
            k = _smooth(u / 0.4)
            arm = [100 + 80 * k, -15 * k, 0]
            tor = [-10 * k, -20 * k, 0]
        elif u < 0.6:
            k = _smooth((u - 0.4) / 0.2)
            arm = [180 + (a_t - 180) * k, -15 + (b_t + 15) * k, 0]
            tor = [-10 + 22 * k, -20 + 35 * k, 0]
        else:
            k = _smooth((u - 0.6) / 0.4)
            arm = [a_t - 40 * k, b_t, 0]
            tor = [12 - 8 * k, 15 - 10 * k, 0]
        self._blend(P, "arm.R", arm, w)
        for i in range(2):
            P["torso"][i] += tor[i] * w
        self._blend(P, "arm.L", [60, -20, 0], w)

    def _a_shield_up(self, P, root, t, t0, t1, w, o):
        self._blend(P, "arm.L", [80, 25, 0], w)
        P["torso"][0] += 6 * w
        P["head"][0] += 8 * w
        root[2] -= 0.06 * w

    def _a_brace(self, P, root, t, t0, t1, w, o):      # crouch behind the shield, spear ready
        self._a_shield_up(P, root, t, t0, t1, w, o)
        self._blend(P, "arm.R", [70, 10, 0], w)
        self._blend(P, "leg.L", [25, 0, 0], w)
        self._blend(P, "leg.R", [-15, 0, 0], w)
        root[2] -= 0.12 * w

    def _a_sit(self, P, root, t, t0, t1, w, o):
        seat = o.get("seat", 0.45)
        self._blend(P, "leg.L", [88, -4, 0], w)
        self._blend(P, "leg.R", [88, 4, 0], w)
        root[2] += (seat - 12 * V) * w
        root[1] -= 0.1 * w

    def _a_kneel(self, P, root, t, t0, t1, w, o):
        self._blend(P, "leg.L", [85, 0, 0], w)
        self._blend(P, "leg.R", [-10, 0, 0], w)
        root[2] -= 0.33 * w
        P["torso"][0] += 8 * w

    def _a_stagger(self, P, root, t, t0, t1, w, o):    # knocked back a step (non-graphic hit reaction)
        u = t - t0
        P["torso"][0] -= 14 * w * math.exp(-u * 3) * (1 + math.sin(u * 9) * 0.3)
        P["head"][0] -= 10 * w * math.exp(-u * 3)
        self._blend(P, "arm.R", [50, 30, 0], w * 0.6)
        root[1] -= 0.2 * w * (1 - math.exp(-u * 4))

    def _a_despair(self, P, root, t, t0, t1, w, o):    # head bowed, hands toward the face
        self._blend(P, "arm.R", [120, -35, 0], w)
        self._blend(P, "arm.L", [120, 35, 0], w)
        P["head"][0] += 22 * w
        P["torso"][0] += 10 * w

    def _a_lament(self, P, root, t, t0, t1, w, o):     # hands clutching the head, hunched, shaking: anguish
        u = t - t0
        sh = 5 * math.sin(u * 11) * (0.4 + 0.6 * math.exp(-u * 0.8))
        self._blend(P, "arm.R", [160 + sh, -32, 0], w)
        self._blend(P, "arm.L", [160 - sh, 32, 0], w)
        P["head"][0] += (12 + 0.6 * sh) * w
        P["torso"][0] += 12 * w

    def _a_stand_up(self, P, root, t, t0, t1, w, o):
        pass

    # ---------------------------------------------------------------- bake
    def bake(self, frames, ground=None, step=2):
        self._ground = ground
        ob = self.ob
        pb = ob.pose.bones
        fs = list(range(1, frames + 1, step))
        if fs[-1] != frames:
            fs.append(frames)
        sc = ob.scale[0]
        for f in fs:
            t = (f - 1) / self.fps
            P, root = self.pose(t)
            p = self.position(t)
            ang = self.facing(t)
            z = self.ground_z(t)
            fwd = Vector((-math.sin(ang), math.cos(ang), 0))
            ob.location = (p.x + fwd.x * root[1], p.y + fwd.y * root[1], z + root[2] * sc + self.z_off)
            ob.rotation_euler = (0, 0, ang)
            ob.keyframe_insert("location", frame=f)
            ob.keyframe_insert("rotation_euler", frame=f)
            for b, (x, y, zr) in P.items():
                pb[b].rotation_euler = (math.radians(x), math.radians(y), math.radians(zr))
                pb[b].keyframe_insert("rotation_euler", frame=f)


def formation(kind, center, heading, rows, cols, spacing=(1.4, 1.7), jitter=0.12, seed=0):
    """Slots of a formation: [(dx_right, dy_forward)] relative to its centre, front row first."""
    import random
    r = random.Random(seed)
    out = []
    for i in range(rows):
        for j in range(cols):
            out.append(((j - (cols - 1) / 2) * spacing[0] + r.uniform(-jitter, jitter),
                        -i * spacing[1] + r.uniform(-jitter, jitter)))
    return out
