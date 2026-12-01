"""
test_cubic_page250.py (v2) - Benchmark Hybride (Q+C), VTracer & Inkvec sur Page 250
Projet Q-Vector.

Corrections critiques v2 :
  1. Isolation de VTracer en sous-processus (si sa DLL Rust plante sur Python 3.15,
     le script ne meurt pas et passe directement à Inkvec).
  2. Moteur Hybride Optimal (choisit L=1 paire, Q=2 paires ou C=3 paires par segment).
  3. Support complet SVG (A/a arcs elliptiques, <circle>, <ellipse>, <rect>) pour Inkvec.
  4. Mesure exacte de la distorsion visuelle de chaque moteur par rapport à l'original.
"""

import sqlite3
import json
import os
import re
import sys
import math
import time
import zlib
import shutil
import tempfile
import subprocess
import argparse
import xml.etree.ElementTree as ET
import numpy as np
from PIL import Image, ImageDraw

try:
    import zstandard as zstd
    HAS_ZSTD = True
except ImportError:
    HAS_ZSTD = False

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.abspath(os.path.join(SCRIPT_DIR, ".."))
DB_PATH = os.path.join(ROOT_DIR, "qcf_tol_3levels.db")

def find_executable(name):
    local_exe = os.path.join(SCRIPT_DIR, f"{name}.exe")
    if os.path.exists(local_exe):
        return local_exe
    return shutil.which(name)

INKVEC_BIN = find_executable("inkvec")
POTRACE_BIN = find_executable("potrace")

def check_vtracer_safe(tmp_dir):
    """Vérifie si vtracer fonctionne sur cette version de Python sans tuer le processus."""
    try:
        import vtracer  # noqa: F401
    except ImportError:
        return False
    test_png = os.path.join(tmp_dir, "vt_probe.png")
    test_svg = os.path.join(tmp_dir, "vt_probe.svg")
    Image.new("RGBA", (32, 32), (255, 255, 255, 255)).save(test_png)
    probe_code = (
        "import vtracer; "
        f"vtracer.convert_image_to_svg_py({test_png!r}, {test_svg!r}, colormode='binary', mode='spline')"
    )
    res = subprocess.run([sys.executable, "-c", probe_code], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return res.returncode == 0 and os.path.exists(test_svg)

# =============================================================================
# 1. OUTILS GÉOMÉTRIQUES & MÉTRIQUES RÉELLES
# =============================================================================
def normalize_cmds(cmds):
    out = []
    for c in cmds:
        if isinstance(c, (list, tuple)):
            out.append(list(c))
        elif isinstance(c, dict):
            t = str(c.get("type") or c.get("op") or "").upper()
            pts = c.get("pts") or c.get("points") or []
            if t in ("M", "MOVETO") and pts:
                out.append(["M", float(pts[0][0]), float(pts[0][1])])
            elif t in ("L", "LINETO") and pts:
                out.append(["L", float(pts[0][0]), float(pts[0][1])])
            elif t in ("Q", "QUADTO", "QCURVETO") and len(pts) >= 2:
                out.append(["Q", float(pts[0][0]), float(pts[0][1]), float(pts[1][0]), float(pts[1][1])])
            elif t in ("C", "CUBICTO", "CURVETO") and len(pts) >= 3:
                out.append(["C", float(pts[0][0]), float(pts[0][1]), float(pts[1][0]), float(pts[1][1]), float(pts[2][0]), float(pts[2][1])])
            elif t in ("Z", "CLOSE", "CLOSEPATH"):
                out.append(["Z"])
    return out

def get_metrics(cmds):
    xs, ys = [], []
    for c in cmds:
        op = c[0]
        if op in ("M", "L"):
            xs.append(c[1]); ys.append(c[2])
        elif op == "Q":
            xs.extend([c[1], c[3]]); ys.extend([c[2], c[4]])
        elif op == "C":
            xs.extend([c[1], c[3], c[5]]); ys.extend([c[2], c[4], c[6]])
    if not xs:
        return 0.0, 0.0, 100.0, 100.0
    return min(xs), min(ys), max(xs), max(ys)

def count_geometry_stats(cmds):
    num_cmds, num_pairs, num_c, num_q, num_l = 0, 0, 0, 0, 0
    for c in cmds:
        op = c[0]
        num_cmds += 1
        if op == "M":
            num_pairs += 1
        elif op == "L":
            num_pairs += 1; num_l += 1
        elif op == "Q":
            num_pairs += 2; num_q += 1
        elif op == "C":
            num_pairs += 3; num_c += 1
    return num_cmds, num_pairs, num_c, num_q, num_l

def split_subpaths(cmds):
    subs, curr = [], []
    for c in cmds:
        if c[0] == "M" and curr:
            subs.append(curr); curr = []
        curr.append(c)
        if c[0] == "Z":
            subs.append(curr); curr = []
    if curr:
        subs.append(curr)
    return subs

def sample_subpath_dense(sub, step=5.0):
    pts = []
    curr = np.array([0.0, 0.0], dtype=np.float64)
    start = np.array([0.0, 0.0], dtype=np.float64)
    for c in sub:
        op = c[0]
        if op == "M":
            curr = np.array([float(c[1]), float(c[2])], dtype=np.float64)
            start = curr.copy()
            pts.append(curr)
        elif op == "L":
            tgt = np.array([float(c[1]), float(c[2])], dtype=np.float64)
            d = np.linalg.norm(tgt - curr)
            steps = max(int(np.ceil(d / step)), 1)
            for i in range(1, steps + 1):
                pts.append(curr + (tgt - curr) * (i / steps))
            curr = tgt
        elif op == "Q":
            p1 = np.array([float(c[1]), float(c[2])], dtype=np.float64)
            p2 = np.array([float(c[3]), float(c[4])], dtype=np.float64)
            est = (np.linalg.norm(p2 - curr) + np.linalg.norm(p1 - curr) + np.linalg.norm(p2 - p1)) * 0.5
            steps = max(int(np.ceil(est / step)), 2)
            for i in range(1, steps + 1):
                t = i / steps
                pts.append((1 - t)**2 * curr + 2 * (1 - t) * t * p1 + t**2 * p2)
            curr = p2
        elif op == "C":
            p1 = np.array([float(c[1]), float(c[2])], dtype=np.float64)
            p2 = np.array([float(c[3]), float(c[4])], dtype=np.float64)
            p3 = np.array([float(c[5]), float(c[6])], dtype=np.float64)
            est = (np.linalg.norm(p3 - curr) + np.linalg.norm(p1 - curr) + np.linalg.norm(p2 - p1) + np.linalg.norm(p3 - p2)) * 0.5
            steps = max(int(np.ceil(est / step)), 3)
            for i in range(1, steps + 1):
                t = i / steps
                pts.append((1 - t)**3 * curr + 3 * (1 - t)**2 * t * p1 + 3 * (1 - t) * t**2 * p2 + t**3 * p3)
            curr = p3
        elif op == "Z":
            d = np.linalg.norm(curr - start)
            if d > 1e-4:
                steps = max(int(np.ceil(d / step)), 1)
                for i in range(1, steps + 1):
                    pts.append(curr + (start - curr) * (i / steps))
            curr = start
    return np.array(pts, dtype=np.float64)

# =============================================================================
# 2. RASTÉRISEUR EXACT (GESTION DES TROUS PAR AIRE SIGNÉE)
# =============================================================================
def signed_polygon_area(poly):
    if len(poly) < 3:
        return 0.0
    x, y = poly[:, 0], poly[:, 1]
    return 0.5 * float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))

def render_glyph_mask(cmds, x_min, y_max, canvas_w, canvas_h, scale, pad=10):
    subs = split_subpaths(cmds)
    sampled_polys = []
    for sub in subs:
        pts = sample_subpath_dense(sub, step=6.0)
        if len(pts) >= 3:
            area = signed_polygon_area(pts)
            if abs(area) > 1.0:
                sampled_polys.append((abs(area), area, pts))

    if not sampled_polys:
        return np.zeros((canvas_h, canvas_w), dtype=bool)

    sampled_polys.sort(key=lambda item: item[0], reverse=True)
    ink_sign = 1.0 if sampled_polys[0][1] >= 0 else -1.0

    master_mask = np.zeros((canvas_h, canvas_w), dtype=bool)
    for _, area, pts in sampled_polys:
        img = Image.new("1", (canvas_w, canvas_h), 0)
        draw = ImageDraw.Draw(img)
        screen_pts = [((p[0] - x_min) * scale + pad, (y_max - p[1]) * scale + pad) for p in pts]
        draw.polygon(screen_pts, fill=1)
        sub_mask = np.array(img, dtype=bool)

        if area * ink_sign >= 0:
            master_mask |= sub_mask
        else:
            master_mask &= ~sub_mask

    return master_mask

# =============================================================================
# 3. MOTEUR HYBRIDE OPTIMAL (CHOIX SEGMENT PAR SEGMENT : L / Q / C)
# =============================================================================
def normalize_vec(v):
    n = np.hypot(v[0], v[1])
    return (v / n) if n > 1e-8 else np.array([1.0, 0.0], dtype=np.float64)

def fit_quad_closed_form(pts):
    n = len(pts)
    B0, B2 = pts[0], pts[-1]
    if n <= 2:
        return B0, (B0 + B2) * 0.5, B2, 0.0, 0
    dists = np.linalg.norm(np.diff(pts, axis=0), axis=1)
    tot = float(np.sum(dists))
    if tot < 1e-7:
        return B0, B0.copy(), B2, 0.0, 0
    t = np.zeros(n, dtype=np.float64)
    t[1:] = np.cumsum(dists) / tot
    b = 2.0 * t * (1.0 - t)
    b2_sum = float(np.sum(b**2))
    if b2_sum < 1e-9:
        B1 = (B0 + B2) * 0.5
    else:
        R = pts - np.outer((1.0 - t)**2, B0) - np.outer(t**2, B2)
        B1 = np.sum(b[:, None] * R, axis=0) / b2_sum
    fitted = np.outer((1.0 - t)**2, B0) + np.outer(2.0 * t * (1.0 - t), B1) + np.outer(t**2, B2)
    errs = np.linalg.norm(pts - fitted, axis=1)
    idx = int(np.argmax(errs))
    return B0, B1, B2, float(errs[idx]), idx

def fit_quad_recursive(pts, epsilon, depth=0):
    if len(pts) < 2: return []
    if len(pts) == 2: return [(pts[0], (pts[0] + pts[1]) * 0.5, pts[1])]
    b0, b1, b2, err, idx = fit_quad_closed_form(pts)
    if err <= epsilon or depth >= 8 or idx <= 0 or idx >= len(pts) - 1:
        return [(b0, b1, b2)]
    return fit_quad_recursive(pts[:idx + 1], epsilon, depth + 1) + fit_quad_recursive(pts[idx:], epsilon, depth + 1)

def fit_cubic_bezier(pts, t1, t2):
    n = len(pts)
    B0, B3 = pts[0], pts[-1]
    chord_len = float(np.linalg.norm(B3 - B0))
    if n <= 2:
        d = max(chord_len, 1e-3) / 3.0
        return B0, B0 + t1 * d, B3 + t2 * d, B3, 0.0, 0
    dists = np.linalg.norm(np.diff(pts, axis=0), axis=1)
    tot = float(np.sum(dists))
    if tot < 1e-7:
        return B0, B0.copy(), B3.copy(), B3, 0.0, 0
    u = np.zeros(n, dtype=np.float64)
    u[1:] = np.cumsum(dists) / tot

    b0 = (1.0 - u) ** 3
    b1 = 3.0 * ((1.0 - u) ** 2) * u
    b2 = 3.0 * (1.0 - u) * (u ** 2)
    b3 = u ** 3

    A1 = b1[:, None] * t1[None, :]
    A2 = b2[:, None] * t2[None, :]
    X = pts - ((b0 + b1)[:, None] * B0[None, :] + (b2 + b3)[:, None] * B3[None, :])

    C00 = float(np.sum(A1 * A1))
    C01 = float(np.sum(A1 * A2))
    C11 = float(np.sum(A2 * A2))
    X0 = float(np.sum(X * A1))
    X1 = float(np.sum(X * A2))

    det = C00 * C11 - C01 * C01
    if abs(det) > 1e-9:
        alpha1 = (X0 * C11 - X1 * C01) / det
        alpha2 = (C00 * X1 - C01 * X0) / det
    else:
        alpha1, alpha2 = -1.0, -1.0

    if alpha1 < 1e-6 or alpha2 < 1e-6 or alpha1 > chord_len * 2.5 or alpha2 > chord_len * 2.5:
        d = max(chord_len, 1e-3) / 3.0
        alpha1, alpha2 = d, d

    B1 = B0 + alpha1 * t1
    B2 = B3 + alpha2 * t2
    fitted = b0[:, None] * B0 + b1[:, None] * B1 + b2[:, None] * B2 + b3[:, None] * B3
    errs = np.linalg.norm(pts - fitted, axis=1)
    idx = int(np.argmax(errs))
    return B0, B1, B2, B3, float(errs[idx]), idx

def fit_cubic_recursive(pts, t1, t2, epsilon, depth=0):
    if len(pts) < 2: return []
    if len(pts) == 2:
        B0, B3 = pts[0], pts[1]
        d = float(np.linalg.norm(B3 - B0)) / 3.0
        return [(B0, B0 + t1 * d, B3 + t2 * d, B3)]
    B0, B1, B2, B3, err, idx = fit_cubic_bezier(pts, t1, t2)
    if err <= epsilon or depth >= 8 or idx <= 0 or idx >= len(pts) - 1:
        return [(B0, B1, B2, B3)]
    t_mid = normalize_vec(pts[min(len(pts) - 1, idx + 1)] - pts[max(0, idx - 1)])
    return fit_cubic_recursive(pts[:idx + 1], t1, -t_mid, epsilon, depth + 1) + fit_cubic_recursive(pts[idx:], t_mid, t2, epsilon, depth + 1)

def line_max_deviation(pts):
    if len(pts) <= 2:
        return 0.0
    p0, p1 = pts[0], pts[-1]
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    chord = np.hypot(dx, dy)
    if chord < 1e-6:
        return float(np.max(np.linalg.norm(pts - p0, axis=1)))
    return float(np.max(np.abs(dx * (pts[:, 1] - p0[1]) - dy * (pts[:, 0] - p0[0])) / chord))

def convert_glyph_hybrid_qc(base_cmds, eps_macro, eps_micro, col_tol, angle_deg):
    """Choisit L (1 paire), Q (2 paires) ou C (3 paires) pour CHAQUE arc selon le coût minimal."""
    subs = split_subpaths(base_cmds)
    result = []
    thresh_rad = np.radians(angle_deg)

    for sub in subs:
        x1, y1, x2, y2 = get_metrics(sub)
        w, h = x2 - x1, y2 - y1
        is_micro = (w < 550.0 and h < 550.0)
        chosen_eps = eps_micro if is_micro else eps_macro

        pts = sample_subpath_dense(sub, step=4.5 if is_micro else 6.0)
        n = len(pts)
        if n < 3:
            result.extend(sub)
            continue

        win = max(2 if is_micro else 3, int(n / 18))
        angles = np.zeros(n)
        for i in range(win, n - win):
            v1, v2 = pts[i] - pts[i - win], pts[i + win] - pts[i]
            d1, d2 = np.hypot(v1[0], v1[1]), np.hypot(v2[0], v2[1])
            if d1 > 1e-4 and d2 > 1e-4:
                angles[i] = np.arccos(np.clip((v1[0] * v2[0] + v1[1] * v2[1]) / (d1 * d2), -1.0, 1.0))

        corners = [0]
        for i in range(win, n - win):
            if angles[i] >= thresh_rad:
                if angles[i] == np.max(angles[max(0, i - win):min(n, i + win + 1)]):
                    if i not in corners:
                        corners.append(i)
        if (n - 1) not in corners:
            corners.append(n - 1)

        result.append(["M", float(round(pts[0][0], 1)), float(round(pts[0][1], 1))])
        for k in range(len(corners) - 1):
            seg = pts[corners[k] : corners[k + 1] + 1]
            if len(seg) < 2:
                continue

            # 1. Test Ligne droite (1 paire)
            if line_max_deviation(seg) <= col_tol:
                result.append(["L", float(round(seg[-1][0], 1)), float(round(seg[-1][1], 1))])
                continue

            # 2. Comparaison Quadratique (2 paires/seg) vs Cubique (3 paires/seg)
            q_curves = fit_quad_recursive(seg, epsilon=chosen_eps)
            q_cost = 2 * len(q_curves)

            k_tan = min(2, len(seg) - 1)
            t1 = normalize_vec(seg[k_tan] - seg[0])
            t2 = normalize_vec(seg[-1 - k_tan] - seg[-1])
            c_curves = fit_cubic_recursive(seg, t1, t2, epsilon=chosen_eps)
            c_cost = 3 * len(c_curves)

            if c_cost < q_cost:
                for b0, b1, b2, b3 in c_curves:
                    result.append([
                        "C",
                        float(round(b1[0], 1)), float(round(b1[1], 1)),
                        float(round(b2[0], 1)), float(round(b2[1], 1)),
                        float(round(b3[0], 1)), float(round(b3[1], 1))
                    ])
            else:
                for b0, b1, b2 in q_curves:
                    result.append([
                        "Q",
                        float(round(b1[0], 1)), float(round(b1[1], 1)),
                        float(round(b2[0], 1)), float(round(b2[1], 1))
                    ])
        result.append(["Z"])
    return result

def run_hybrid_qc_rdo(base_cmds, max_distortion=0.05):
    x1, y1, x2, y2 = get_metrics(base_cmds)
    w_upm, h_upm = max(x2 - x1, 50.0), max(y2 - y1, 50.0)
    scale, pad = 0.08, 12
    cw, ch = int(w_upm * scale) + 2 * pad, int(h_upm * scale) + 2 * pad
    ref_mask = render_glyph_mask(base_cmds, x1, y2, cw, ch, scale, pad=pad)
    ref_area = int(np.sum(ref_mask))

    _, orig_pairs, _, _, _ = count_geometry_stats(base_cmds)
    if ref_area < 40:
        return base_cmds, 0.0

    # Balayage optimisé pour fusionner les arcs de Q en grands C
    grid = [
        (45.0, 1.8, 5.5, 12.0),
        (48.0, 2.2, 7.0, 22.0),
        (52.0, 2.8, 9.0, 36.0),
        (56.0, 3.2, 11.0, 52.0),
    ]
    best_cmds = base_cmds
    best_pairs = orig_pairs
    best_dist = 0.0

    for angle, col_tol, e_mic, e_mac in grid:
        cand = convert_glyph_hybrid_qc(base_cmds, e_mac, e_mic, col_tol, angle)
        _, cand_pairs, _, _, _ = count_geometry_stats(cand)
        if cand_pairs >= best_pairs:
            continue
        cand_mask = render_glyph_mask(cand, x1, y2, cw, ch, scale, pad=pad)
        diff = int(np.sum(np.logical_xor(ref_mask, cand_mask)))
        dist = diff / float(ref_area)
        admissible = max(max_distortion, 8.0 / float(ref_area))
        if dist <= admissible:
            best_cmds = cand
            best_pairs = cand_pairs
            best_dist = dist

    return best_cmds, best_dist

# =============================================================================
# 4. PARSEUR SVG COMPLET (INCLUANT ARCS ELLIPTIQUES 'A/a' ET '<circle>')
# =============================================================================
SVG_TOKEN_RE = re.compile(r'([a-zA-Z]|[-+]?(?:\d*\.\d+|\d+)(?:[eE][-+]?\d+)?)')

def is_light_fill(fill_str):
    if not fill_str:
        return False
    f = fill_str.strip().lower()
    if f in ("none", "transparent", "white", "#fff", "#ffffff", "#fefefe"):
        return True
    if f.startswith("#") and len(f) == 7:
        try:
            r, g, b = int(f[1:3], 16), int(f[3:5], 16), int(f[5:7], 16)
            return r > 200 and g > 200 and b > 200
        except ValueError:
            pass
    return False

def svg_arc_to_cubics(x1, y1, rx, ry, phi_deg, fA, fS, x2, y2):
    """Conversion exacte W3C SVG Elliptical Arc -> Courbes Cubiques (C)."""
    if abs(x1 - x2) < 1e-6 and abs(y1 - y2) < 1e-6:
        return []
    if rx == 0 or ry == 0:
        return [("L", x2, y2)]
    rx, ry = abs(rx), abs(ry)
    phi = math.radians(phi_deg % 360.0)
    cp, sp = math.cos(phi), math.sin(phi)
    dx2, dy2 = (x1 - x2) * 0.5, (y1 - y2) * 0.5
    x1p = cp * dx2 + sp * dy2
    y1p = -sp * dx2 + cp * dy2

    lam = (x1p * x1p) / (rx * rx) + (y1p * y1p) / (ry * ry)
    if lam > 1.0:
        s = math.sqrt(lam)
        rx *= s; ry *= s

    rx2, ry2 = rx * rx, ry * ry
    x1p2, y1p2 = x1p * x1p, y1p * y1p
    den = rx2 * y1p2 + ry2 * x1p2
    num = max(0.0, rx2 * ry2 - rx2 * y1p2 - ry2 * x1p2)
    cf = math.sqrt(num / den) if den > 1e-12 else 0.0
    if fA == fS:
        cf = -cf
    cxp = cf * (rx * y1p) / ry
    cyp = cf * (-ry * x1p) / rx
    cx = cp * cxp - sp * cyp + (x1 + x2) * 0.5
    cy = sp * cxp + cp * cyp + (y1 + y2) * 0.5

    def vec_ang(ux, uy, vx, vy):
        dot = ux * vx + uy * vy
        lu = math.hypot(ux, uy) * math.hypot(vx, vy)
        ang = math.acos(max(-1.0, min(1.0, dot / lu))) if lu > 1e-12 else 0.0
        return -ang if (ux * vy - uy * vx < 0) else ang

    t1 = vec_ang(1.0, 0.0, (x1p - cxp) / rx, (y1p - cyp) / ry)
    dt = vec_ang((x1p - cxp) / rx, (y1p - cyp) / ry, (-x1p - cxp) / rx, (-y1p - cyp) / ry)
    if not fS and dt > 0: dt -= 2.0 * math.pi
    if fS and dt < 0: dt += 2.0 * math.pi

    n_segs = max(1, int(math.ceil(abs(dt) / (math.pi * 0.5))))
    delta = dt / n_segs
    out = []
    for k in range(n_segs):
        a1 = t1 + k * delta
        a2 = a1 + delta
        alpha = (4.0 / 3.0) * math.tan((a2 - a1) * 0.25)
        ca1, sa1 = math.cos(a1), math.sin(a1)
        ca2, sa2 = math.cos(a2), math.sin(a2)
        c1u = (ca1 - alpha * sa1, sa1 + alpha * ca1)
        c2u = (ca2 + alpha * sa2, sa2 - alpha * ca2)
        p2u = (ca2, sa2)

        def mpt(u, v):
            sx, sy = u * rx, v * ry
            return (cp * sx - sp * sy + cx, sp * sx + cp * sy + cy)

        c1, c2, p2 = mpt(*c1u), mpt(*c2u), mpt(*p2u)
        out.append(("C", c1[0], c1[1], c2[0], c2[1], p2[0], p2[1]))
    return out

def parse_svg_d_to_cmds(d_str, tx=0.0, ty=0.0, sx=1.0, sy=1.0):
    tokens = SVG_TOKEN_RE.findall(d_str)
    cmds = []
    i = 0
    cx, cy, start_x, start_y, last_cp_x, last_cp_y = 0.0, 0.0, 0.0, 0.0, 0.0, 0.0
    last_op, curr_op = "", ""

    def tr(x, y):
        return (x * sx + tx, y * sy + ty)

    while i < len(tokens):
        tok = tokens[i]
        if tok.isalpha():
            curr_op = tok
            i += 1
            if curr_op in ("Z", "z"):
                cmds.append(["Z"])
                cx, cy = start_x, start_y
                last_op = "Z"
            continue

        if curr_op in ("M", "m"):
            x, y = float(tokens[i]), float(tokens[i + 1]); i += 2
            if curr_op == "m": x += cx; y += cy
            cx, cy = x, y; start_x, start_y = x, y
            p = tr(x, y); cmds.append(["M", p[0], p[1]])
            curr_op = "L" if curr_op == "M" else "l"
            last_op = "M"
        elif curr_op in ("L", "l"):
            x, y = float(tokens[i]), float(tokens[i + 1]); i += 2
            if curr_op == "l": x += cx; y += cy
            cx, cy = x, y
            p = tr(x, y); cmds.append(["L", p[0], p[1]])
            last_op = "L"
        elif curr_op in ("H", "h"):
            x = float(tokens[i]); i += 1
            if curr_op == "h": x += cx
            cx = x
            p = tr(cx, cy); cmds.append(["L", p[0], p[1]])
            last_op = "L"
        elif curr_op in ("V", "v"):
            y = float(tokens[i]); i += 1
            if curr_op == "v": y += cy
            cy = y
            p = tr(cx, cy); cmds.append(["L", p[0], p[1]])
            last_op = "L"
        elif curr_op in ("C", "c"):
            x1, y1, x2, y2, x, y = [float(tokens[i + k]) for k in range(6)]; i += 6
            if curr_op == "c": x1 += cx; y1 += cy; x2 += cx; y2 += cy; x += cx; y += cy
            last_cp_x, last_cp_y = x2, y2; cx, cy = x, y
            p1, p2, p3 = tr(x1, y1), tr(x2, y2), tr(x, y)
            cmds.append(["C", p1[0], p1[1], p2[0], p2[1], p3[0], p3[1]])
            last_op = "C"
        elif curr_op in ("S", "s"):
            x2, y2, x, y = [float(tokens[i + k]) for k in range(4)]; i += 4
            if curr_op == "s": x2 += cx; y2 += cy; x += cx; y += cy
            x1, y1 = (2 * cx - last_cp_x, 2 * cy - last_cp_y) if last_op in ("C", "S") else (cx, cy)
            last_cp_x, last_cp_y = x2, y2; cx, cy = x, y
            p1, p2, p3 = tr(x1, y1), tr(x2, y2), tr(x, y)
            cmds.append(["C", p1[0], p1[1], p2[0], p2[1], p3[0], p3[1]])
            last_op = "C"
        elif curr_op in ("Q", "q"):
            x1, y1, x, y = [float(tokens[i + k]) for k in range(4)]; i += 4
            if curr_op == "q": x1 += cx; y1 += cy; x += cx; y += cy
            last_cp_x, last_cp_y = x1, y1; cx, cy = x, y
            p1, p2 = tr(x1, y1), tr(x, y)
            cmds.append(["Q", p1[0], p1[1], p2[0], p2[1]])
            last_op = "Q"
        elif curr_op in ("T", "t"):
            x, y = float(tokens[i]), float(tokens[i + 1]); i += 2
            if curr_op == "t": x += cx; y += cy
            x1, y1 = (2 * cx - last_cp_x, 2 * cy - last_cp_y) if last_op in ("Q", "T") else (cx, cy)
            last_cp_x, last_cp_y = x1, y1; cx, cy = x, y
            p1, p2 = tr(x1, y1), tr(x, y)
            cmds.append(["Q", p1[0], p1[1], p2[0], p2[1]])
            last_op = "Q"
        elif curr_op in ("A", "a"):
            rx, ry, rot = float(tokens[i]), float(tokens[i + 1]), float(tokens[i + 2])
            fA, fS = int(float(tokens[i + 3])), int(float(tokens[i + 4]))
            x, y = float(tokens[i + 5]), float(tokens[i + 6]); i += 7
            if curr_op == "a": x += cx; y += cy
            segs = svg_arc_to_cubics(cx, cy, rx, ry, rot, fA, fS, x, y)
            cx, cy = x, y
            for s in segs:
                if s[0] == "L":
                    p = tr(s[1], s[2]); cmds.append(["L", p[0], p[1]])
                else:
                    p1, p2, p3 = tr(s[1], s[2]), tr(s[3], s[4]), tr(s[5], s[6])
                    cmds.append(["C", p1[0], p1[1], p2[0], p2[1], p3[0], p3[1]])
            last_op = "C"
        else:
            i += 1
    return cmds

def parse_svg_string_to_upm_cmds(svg_str, x_min, y_max, scale, pad):
    root = ET.fromstring(svg_str)
    all_cmds = []

    def to_upm(x, y):
        return (round((x - pad) / scale + x_min, 1), round(y_max - (y - pad) / scale, 1))

    def walk(node, acc_tx, acc_ty, acc_sx, acc_sy):
        tf = node.get("transform", "")
        tx, ty, sx, sy = 0.0, 0.0, 1.0, 1.0
        m_tr = re.search(r'translate\(\s*([-\d.eE+]+)(?:[,\s]+([-\d.eE+]+))?\s*\)', tf)
        if m_tr:
            tx = float(m_tr.group(1)); ty = float(m_tr.group(2)) if m_tr.group(2) else 0.0
        m_sc = re.search(r'scale\(\s*([-\d.eE+]+)(?:[,\s]+([-\d.eE+]+))?\s*\)', tf)
        if m_sc:
            sx = float(m_sc.group(1)); sy = float(m_sc.group(2)) if m_sc.group(2) else sx

        new_tx = acc_tx + tx * acc_sx
        new_ty = acc_ty + ty * acc_sy
        new_sx = acc_sx * sx
        new_sy = acc_sy * sy

        tag = node.tag.split("}")[-1]
        fill = node.get("fill", "")
        fill_op = node.get("fill-opacity", "1")
        try:
            invisible = float(fill_op) <= 0.01
        except ValueError:
            invisible = False

        if not is_light_fill(fill) and not invisible:
            if tag == "path":
                d = node.get("d", "")
                if d:
                    for c in parse_svg_d_to_cmds(d, new_tx, new_ty, new_sx, new_sy):
                        op = c[0]
                        if op in ("M", "L"):
                            all_cmds.append([op, *to_upm(c[1], c[2])])
                        elif op == "Q":
                            all_cmds.append(["Q", *to_upm(c[1], c[2]), *to_upm(c[3], c[4])])
                        elif op == "C":
                            all_cmds.append(["C", *to_upm(c[1], c[2]), *to_upm(c[3], c[4]), *to_upm(c[5], c[6])])
                        elif op == "Z":
                            all_cmds.append(["Z"])
            elif tag == "circle":
                cx_s = float(node.get("cx", 0)) * new_sx + new_tx
                cy_s = float(node.get("cy", 0)) * new_sy + new_ty
                r_s = float(node.get("r", 0)) * abs(new_sx)
                if r_s > 0.2:
                    ux, uy = to_upm(cx_s, cy_s)
                    ur = round(r_s / scale, 1)
                    k = round(0.5522847498 * ur, 1)
                    all_cmds.extend([
                        ["M", round(ux + ur, 1), uy],
                        ["C", round(ux + ur, 1), round(uy + k, 1), round(ux + k, 1), round(uy + ur, 1), ux, round(uy + ur, 1)],
                        ["C", round(ux - k, 1), round(uy + ur, 1), round(ux - ur, 1), round(uy + k, 1), round(ux - ur, 1), uy],
                        ["C", round(ux - ur, 1), round(uy - k, 1), round(ux - k, 1), round(uy - ur, 1), ux, round(uy - ur, 1)],
                        ["C", round(ux + k, 1), round(uy - ur, 1), round(ux + ur, 1), round(uy - k, 1), round(ux + ur, 1), uy],
                        ["Z"]
                    ])
            elif tag == "ellipse":
                cx_s = float(node.get("cx", 0)) * new_sx + new_tx
                cy_s = float(node.get("cy", 0)) * new_sy + new_ty
                rx_s = float(node.get("rx", 0)) * abs(new_sx)
                ry_s = float(node.get("ry", 0)) * abs(new_sy)
                if rx_s > 0.2 and ry_s > 0.2:
                    ux, uy = to_upm(cx_s, cy_s)
                    urx, ury = round(rx_s / scale, 1), round(ry_s / scale, 1)
                    kx, ky = round(0.5522847498 * urx, 1), round(0.5522847498 * ury, 1)
                    all_cmds.extend([
                        ["M", round(ux + urx, 1), uy],
                        ["C", round(ux + urx, 1), round(uy + ky, 1), round(ux + kx, 1), round(uy + ury, 1), ux, round(uy + ury, 1)],
                        ["C", round(ux - kx, 1), round(uy + ury, 1), round(ux - urx, 1), round(uy + ky, 1), round(ux - urx, 1), uy],
                        ["C", round(ux - urx, 1), round(uy - ky, 1), round(ux - kx, 1), round(uy - ury, 1), ux, round(uy - ury, 1)],
                        ["C", round(ux + kx, 1), round(uy - ury, 1), round(ux + urx, 1), round(uy - ky, 1), round(ux + urx, 1), uy],
                        ["Z"]
                    ])

        for child in node:
            walk(child, new_tx, new_ty, new_sx, new_sy)

    walk(root, 0.0, 0.0, 1.0, 1.0)
    return all_cmds

def trace_with_external_rasterizer(base_cmds, engine_name, tmp_dir):
    x1, y1, x2, y2 = get_metrics(base_cmds)
    w_upm, h_upm = max(x2 - x1, 50.0), max(y2 - y1, 50.0)
    scale, pad = 0.45, 24
    cw, ch = int(w_upm * scale) + 2 * pad, int(h_upm * scale) + 2 * pad
    ref_mask_hi = render_glyph_mask(base_cmds, x1, y2, cw, ch, scale, pad=pad)

    # Image opaque noir/blanc pour Potrace/VTracer, ou RGBA transparent pour Inkvec (trous parfaits)
    if engine_name == "inkvec":
        rgba = np.zeros((ch, cw, 4), dtype=np.uint8)
        rgba[ref_mask_hi] = [0, 0, 0, 255]
        png_path = os.path.join(tmp_dir, "ink_in.png")
        svg_path = os.path.join(tmp_dir, "ink_out.svg")
        Image.fromarray(rgba, mode="RGBA").save(png_path)
        subprocess.run([INKVEC_BIN, png_path, "-o", svg_path, "--mode", "quality"], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        with open(svg_path, "r", encoding="utf-8") as f:
            out_cmds = parse_svg_string_to_upm_cmds(f.read(), x1, y2, scale, pad)
    elif engine_name == "vtracer":
        import vtracer
        arr = np.where(ref_mask_hi, 0, 255).astype(np.uint8)
        png_path = os.path.join(tmp_dir, "vt_in.png")
        svg_path = os.path.join(tmp_dir, "vt_out.svg")
        Image.fromarray(arr, mode="L").convert("RGBA").save(png_path)
        vtracer.convert_image_to_svg_py(
            png_path, svg_path,
            colormode="binary", mode="spline",
            filter_speckle=4, corner_threshold=55,
            length_threshold=4.5, max_iterations=10,
            splice_threshold=45, path_precision=2,
        )
        with open(svg_path, "r", encoding="utf-8") as f:
            out_cmds = parse_svg_string_to_upm_cmds(f.read(), x1, y2, scale, pad)
    elif engine_name == "potrace":
        arr = np.where(ref_mask_hi, 0, 255).astype(np.uint8)
        bmp_path = os.path.join(tmp_dir, "po_in.bmp")
        svg_path = os.path.join(tmp_dir, "po_out.svg")
        Image.fromarray(arr, mode="L").save(bmp_path)
        subprocess.run([POTRACE_BIN, bmp_path, "-s", "-o", svg_path, "-a", "1.0", "-O", "0.2"], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        with open(svg_path, "r", encoding="utf-8") as f:
            out_cmds = parse_svg_string_to_upm_cmds(f.read(), x1, y2, scale, pad)
    else:
        return base_cmds, 0.0

    # Mesure exacte de distorsion vs original
    ref_area = int(np.sum(ref_mask_hi))
    if ref_area > 0 and out_cmds:
        cand_mask_hi = render_glyph_mask(out_cmds, x1, y2, cw, ch, scale, pad=pad)
        dist = int(np.sum(np.logical_xor(ref_mask_hi, cand_mask_hi))) / float(ref_area)
    else:
        dist = 1.0
    return (out_cmds if out_cmds else base_cmds), dist

# =============================================================================
# 5. SIMULATION RÉELLE DE COMPRESSION BINAIRE (.QVEC)
# =============================================================================
def encode_zigzag(n):
    return ((n << 1) ^ (n >> 31)) & 0xFFFFFFFF

def write_varint(buf, val):
    while val >= 0x80:
        buf.append((val & 0x7F) | 0x80)
        val >>= 7
    buf.append(val)

def simulate_qvec_bytes(cmds_list, use_cubic_huffman=True):
    raw_stream = bytearray()
    for cmds in cmds_list:
        bit_buf, bit_cnt = 0, 0
        op_bytes, coord_bytes = bytearray(), bytearray()
        lx, ly = 0, 0

        def push_bits(val, nbits):
            nonlocal bit_buf, bit_cnt
            for b in range(nbits - 1, -1, -1):
                bit_buf = (bit_buf << 1) | ((val >> b) & 1)
                bit_cnt += 1
                if bit_cnt == 8:
                    op_bytes.append(bit_buf); bit_buf = 0; bit_cnt = 0

        for c in cmds:
            op = c[0]
            if use_cubic_huffman:
                if op == "C": push_bits(0b0, 1)
                elif op == "L": push_bits(0b10, 2)
                elif op == "M": push_bits(0b110, 3)
                elif op == "Z": push_bits(0b1110, 4)
                elif op == "Q": push_bits(0b1111, 4)
            else:
                if op == "Z": push_bits(0, 2)
                elif op == "M": push_bits(1, 2)
                elif op == "L": push_bits(2, 2)
                elif op == "Q": push_bits(3, 2)

            if op in ("M", "L"):
                x, y = int(round(c[1])), int(round(c[2]))
                write_varint(coord_bytes, encode_zigzag(x - lx))
                write_varint(coord_bytes, encode_zigzag(y - ly))
                lx, ly = x, y
            elif op == "Q":
                cx, cy = int(round(c[1])), int(round(c[2]))
                x, y = int(round(c[3])), int(round(c[4]))
                write_varint(coord_bytes, encode_zigzag(cx - lx))
                write_varint(coord_bytes, encode_zigzag(cy - ly))
                write_varint(coord_bytes, encode_zigzag(x - cx))
                write_varint(coord_bytes, encode_zigzag(y - cy))
                lx, ly = x, y
            elif op == "C":
                c1x, c1y = int(round(c[1])), int(round(c[2]))
                c2x, c2y = int(round(c[3])), int(round(c[4]))
                x, y = int(round(c[5])), int(round(c[6]))
                write_varint(coord_bytes, encode_zigzag(c1x - lx))
                write_varint(coord_bytes, encode_zigzag(c1y - ly))
                write_varint(coord_bytes, encode_zigzag(c2x - c1x))
                write_varint(coord_bytes, encode_zigzag(c2y - c1y))
                write_varint(coord_bytes, encode_zigzag(x - c2x))
                write_varint(coord_bytes, encode_zigzag(y - c2y))
                lx, ly = x, y

        if bit_cnt > 0:
            op_bytes.append(bit_buf << (8 - bit_cnt))
        raw_stream.extend(op_bytes)
        raw_stream.extend(coord_bytes)

    if HAS_ZSTD:
        comp = zstd.ZstdCompressor(level=19).compress(bytes(raw_stream))
    else:
        comp = zlib.compress(bytes(raw_stream), level=9)
    return len(raw_stream), len(comp)

# =============================================================================
# 6. RENDU SVG PAGE
# =============================================================================
def cmds_to_svg_d(cmds):
    parts = []
    for c in cmds:
        op = c[0]
        if op == "M": parts.append(f"M {c[1]:.1f} {c[2]:.1f}")
        elif op == "L": parts.append(f"L {c[1]:.1f} {c[2]:.1f}")
        elif op == "Q": parts.append(f"Q {c[1]:.1f} {c[2]:.1f} {c[3]:.1f} {c[4]:.1f}")
        elif op == "C": parts.append(f"C {c[1]:.1f} {c[2]:.1f} {c[3]:.1f} {c[4]:.1f} {c[5]:.1f} {c[6]:.1f}")
        elif op == "Z": parts.append("Z")
    return " ".join(parts)

def build_page_svg(page_words, glyph_dict, waqf_dict):
    lines = {}
    for w in page_words:
        lines.setdefault(w['line'], []).append(w)

    max_nat_w = 0.0
    for lno, wlist in lines.items():
        tot = sum(w['adv'] for w in wlist)
        nat = tot + max(0, len(wlist) - 1) * 450.0
        if nat > max_nat_w: max_nat_w = nat
    col_w = max(max_nat_w, 24000.0)
    center_x = col_w / 2.0

    baseline = 4500.0
    svg_els = []
    for lno in sorted(lines.keys()):
        wlist = lines[lno]
        tot = sum(w['adv'] for w in wlist)
        k = len(wlist)
        nat = tot + max(0, k - 1) * 450.0
        should_center = (k <= 3 or nat < 0.88 * col_w)
        if should_center:
            gap = 450.0 if k > 1 else 0.0
            lw = tot + max(0, k - 1) * gap
            curr_x = center_x + lw / 2.0
        else:
            rem = col_w - tot
            gap = rem / (k - 1) if (rem > 0 and k > 1) else 250.0
            curr_x = col_w

        for w in wlist:
            curr_x -= w['adv']
            d = cmds_to_svg_d(glyph_dict.get(w['gid'], []))
            if d:
                svg_els.append(f'<g transform="translate({curr_x:.1f}, {baseline:.1f}) scale(1, -1)"><path d="{d}" fill="#111" fill-rule="evenodd"/></g>')
            if w['waqf_code'] > 0 and w['waqf_code'] in waqf_dict:
                sx, sy = curr_x + w['ax'], baseline - w['ay']
                svg_els.append(f'<g transform="translate({sx:.1f}, {sy:.1f}) scale(1, -1)"><path d="{waqf_dict[w["waqf_code"]]}" fill="#111" fill-rule="evenodd"/></g>')
            curr_x -= gap
        baseline += 4600.0 if (should_center and k <= 3) else 3850.0

    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="-1500 0 {col_w + 3000:.1f} {baseline + 2000:.1f}" style="background:#fdfbf7;">{"".join(svg_els)}</svg>'

# =============================================================================
# 7. MAIN
# =============================================================================
def main():
    parser = argparse.ArgumentParser(description="Benchmark Quadratique vs Cubique sur Page 250")
    parser.add_argument("--page", type=int, default=250)
    args = parser.parse_args()
    page_num = args.page

    tmp_dir = tempfile.mkdtemp(prefix="qvec_cubic_")
    vtracer_ok = check_vtracer_safe(tmp_dir)

    print("=" * 92)
    print(f" 🧪 BENCHMARK QUADRATIQUE (Q) vs CUBIQUE (C) v2 — PAGE {page_num}")
    print("=" * 92)
    print(f"  • Hybride Q+C Direct (Schneider C) : ✔ ACTIF (Natif)")
    print(f"  • VTracer (Rust CLI/Python)        : {'✔ ACTIF' if vtracer_ok else '⚠ Inactif (DLL incompatible Python 3.15 ou absent)'}")
    print(f"  • Inkvec (Rust SoTA 2026)          : {'✔ ACTIF (' + os.path.basename(INKVEC_BIN) + ')' if INKVEC_BIN else '⚠ Absent'}")
    print(f"  • Potrace (C Classique N&B)        : {'✔ ACTIF' if POTRACE_BIN else '⚠ Absent'}")
    print("=" * 92)

    if not os.path.exists(DB_PATH):
        print(f"❌ Base introuvable : {DB_PATH}")
        shutil.rmtree(tmp_dir, ignore_errors=True)
        return

    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM archetype_glyphs;")
    total_db_archetypes = cur.fetchone()[0]

    waqf_dict = {}
    cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='waqf_glyphs';")
    if cur.fetchone():
        for code, pj in cur.execute("SELECT waqf_code, path_commands FROM waqf_glyphs;").fetchall():
            waqf_dict[code] = cmds_to_svg_d(normalize_cmds(json.loads(pj)))

    cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='layout_waqfs';")
    has_lw = cur.fetchone() is not None
    query = """
        SELECT m.word_id, m.line_number, m.word_position, m.archetype_id,
               a.text_content, a.advance_width, a.optimized_path_commands,
               {waqf_cols}
        FROM mushaf_layout_optimized m
        JOIN archetype_glyphs a ON m.archetype_id = a.archetype_id
        {waqf_join}
        WHERE m.page_number = ?
        ORDER BY m.line_number ASC, m.word_position ASC;
    """.format(
        waqf_cols="COALESCE(w.waqf_code, 0), COALESCE(w.anchor_x, 0.0), COALESCE(w.anchor_y, 0.0)" if has_lw else "0, 0.0, 0.0",
        waqf_join="LEFT JOIN layout_waqfs w ON m.word_id = w.word_id" if has_lw else ""
    )
    rows = cur.execute(query, (page_num,)).fetchall()
    conn.close()

    page_words, unique_glyphs = [], {}
    for wid, lno, pos, gid, txt, adv, pj, wc, ax, ay in rows:
        page_words.append({'wid': wid, 'line': lno, 'pos': pos, 'gid': gid, 'text': txt or "", 'adv': adv or 1200.0, 'waqf_code': wc, 'ax': ax, 'ay': ay})
        if gid not in unique_glyphs:
            unique_glyphs[gid] = normalize_cmds(json.loads(pj))

    gids = list(unique_glyphs.keys())
    print(f"-> Page {page_num} : {len(page_words)} mots ({len(gids)} archétypes uniques).\n")

    engines = [
        ("original_q", "Original (Q Actuel)", False),
        ("hybrid_qc", "Hybride Q+C Direct", True),
    ]
    if vtracer_ok: engines.append(("vtracer", "VTracer (Rust Spline)", True))
    if INKVEC_BIN: engines.append(("inkvec", "Inkvec (Rust SoTA 2026)", True))
    if POTRACE_BIN: engines.append(("potrace", "Potrace (C N&B)", True))

    results = {}
    try:
        for key, label, is_cubic in engines:
            t0 = time.time()
            g_dict = {}
            tot_cmds, tot_pairs, tot_c, tot_q, tot_l = 0, 0, 0, 0, 0
            dists = []

            for idx, gid in enumerate(gids):
                if key not in ("original_q",) and ((idx + 1) % 10 == 0 or idx == 0 or idx + 1 == len(gids)):
                    print(f"   -> [{label}] {idx + 1}/{len(gids)} mots...", end="\r", flush=True)

                base = unique_glyphs[gid]
                if key == "original_q":
                    out, d = base, 0.0
                elif key == "hybrid_qc":
                    out, d = run_hybrid_qc_rdo(base, max_distortion=0.05)
                else:
                    out, d = trace_with_external_rasterizer(base, key, tmp_dir)

                g_dict[gid] = out
                dists.append(d)
                nc, np_cnt, c_cnt, q_cnt, l_cnt = count_geometry_stats(out)
                tot_cmds += nc; tot_pairs += np_cnt; tot_c += c_cnt; tot_q += q_cnt; tot_l += l_cnt

            elapsed = time.time() - t0
            raw_b, comp_b = simulate_qvec_bytes([g_dict[g] for g in gids], use_cubic_huffman=is_cubic)
            scale_factor = total_db_archetypes / len(gids)
            comp_b_est = comp_b if HAS_ZSTD else comp_b * 0.88
            proj_qvec_mb = (comp_b_est * scale_factor) / 1_048_576.0 + 0.74
            avg_dist = (sum(dists) / len(dists)) * 100.0

            results[key] = {
                'label': label, 'dict': g_dict, 'cmds': tot_cmds, 'pairs': tot_pairs,
                'c': tot_c, 'q': tot_q, 'l': tot_l, 'time': elapsed, 'avg_dist': avg_dist,
                'proj_mb': proj_qvec_mb,
                'svg': build_page_svg(page_words, g_dict, waqf_dict)
            }
            print(" " * 70, end="\r")
            print(f"✔ [{label:<24}] {elapsed:5.1f}s | Paires: {tot_pairs:6,} | C:{tot_c:<4} Q:{tot_q:<4} L:{tot_l:<4} | Dist:{avg_dist:4.1f}% | Proj: {proj_qvec_mb:.2f} Mo")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    orig_pairs = results["original_q"]["pairs"]
    print("\n" + "=" * 102)
    print(f" 📊 COMPARATIF FINAL SUR PAGE {page_num} ({len(gids)} archétypes uniques)")
    print("=" * 102)
    print(f" {'Moteur':<26} | {'C / Q / L':<18} | {'Paires (x,y)':>12} | {'Gain':>8} | {'Dist.':>6} | {'Proj. .qvec':>11}")
    print("─" * 102)
    for key, _, _ in engines:
        r = results[key]
        gain = ((r['pairs'] - orig_pairs) / orig_pairs) * 100.0
        cql = f"{r['c']}/{r['q']}/{r['l']}"
        print(f" {r['label']:<26} | {cql:<18} | {r['pairs']:>12,} | {gain:>+7.1f}% | {r['avg_dist']:>5.1f}% | {r['proj_mb']:>8.2f} Mo")
    print("=" * 102)

    cards = []
    for key, _, _ in engines:
        r = results[key]
        gain = ((r['pairs'] - orig_pairs) / orig_pairs) * 100.0
        cards.append(f"""
        <div class="col">
            <div class="badge-bar">
                <strong>{r['label']}</strong>
                <span>{r['pairs']:,} paires ({gain:+.1f}%) | Dist: {r['avg_dist']:.1f}% | Proj: <strong>{r['proj_mb']:.2f} Mo</strong></span>
            </div>
            <div class="svg-box">{r['svg']}</div>
        </div>""")

    html = f"""<!DOCTYPE html>
<html lang="fr">
<head>
    <meta charset="UTF-8">
    <title>Q-Vector | Benchmark Cubique v2 Page {page_num}</title>
    <style>
        body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: #0b1120; color: #f8fafc; margin: 0; padding: 20px; }}
        h1 {{ color: #38bdf8; margin-top: 0; font-size: 22px; }}
        .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(460px, 1fr)); gap: 20px; }}
        .col {{ background: #1e293b; border: 1px solid #334155; border-radius: 12px; overflow: hidden; }}
        .badge-bar {{ padding: 14px 18px; background: #162032; border-bottom: 1px solid #334155; display: flex; justify-content: space-between; font-size: 12px; }}
        .svg-box {{ background: #fdfbf7; padding: 16px; }}
        .svg-box svg {{ width: 100%; height: auto; display: block; }}
    </style>
</head>
<body>
    <h1>🧪 BENCHMARK QUADRATIQUE (Q) vs CUBIQUE (C) v2 — PAGE {page_num}</h1>
    <p style="color:#94a3b8; font-size:13px;">Zoome avec Ctrl+Molette pour comparer la finesse de Inkvec, du moteur hybride Q+C et de l'original.</p>
    <div class="grid">{''.join(cards)}</div>
</body>
</html>"""

    out_html = os.path.join(SCRIPT_DIR, f"cubic_benchmark_page_{page_num:03d}.html")
    with open(out_html, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"👉 Ouvre le comparatif visuel dans ton navigateur : {os.path.basename(out_html)}")

if __name__ == "__main__":
    main()