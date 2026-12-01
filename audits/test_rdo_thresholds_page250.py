"""
test_rdo_thresholds_page250.py - Sweep Multi-Seuils (7.5% à 11.0%) en UNE SEULE PASSE
Projet Q-Vector.

- 100% LECTURE SEULE (ne modifie aucune base).
- Récupère les courbes vierges pré-RDO (0%) depuis `qcf_optimized.db` pour une comparaison loyale.
- Évalue simultanément : 7.5%, 8.0%, 8.5%, 9.0%, 9.5%, 10.0%, 10.5%, 11.0%.
- Calcule le gain exact de points et la projection réelle du poids .qvec (Mo) pour chaque palier.
- Génère `rdo_sweep_page_250.html` avec :
    * Loupe Zoom x5 sur les 6 mots les plus exigeants de la page
    * Superposition fantôme (Original 0% en rouge derrière) pour voir le moindre écart
    * Comparateur pleine page côte-à-côte avec sélecteur de % et zoom intégré
"""

import sqlite3
import json
import os
import re
import time
import zlib
import argparse
import multiprocessing
import numpy as np
from PIL import Image, ImageDraw

try:
    import zstandard as zstd
    HAS_ZSTD = True
except ImportError:
    HAS_ZSTD = False

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.abspath(os.path.join(SCRIPT_DIR, ".."))
DB_3L = os.path.join(ROOT_DIR, "qcf_tol_3levels.db")
DB_OPT = os.path.join(ROOT_DIR, "qcf_optimized.db")

DEFAULT_THRESHOLDS = [0.075, 0.080, 0.085, 0.090, 0.095, 0.100, 0.105, 0.110]

# =============================================================================
# CHIRURGIE WAQF CERTIFIÉE (POUR RECONSTRUIRE LE 0% VIERGE DEPUIS qcf_optimized.db)
# =============================================================================
ALL_72_IDS = set([
    98, 99, 928, 974, 975, 1846, 2484, 3047, 3113, 4012, 4613, 5025, 5117,
    5350, 5394, 5941, 6278, 6797, 7573, 7909, 8987, 9320, 9321, 9336, 9405,
    9877, 9904, 9981, 10051, 10380, 10568, 10700, 11406, 11432, 11791, 12737,
    12933, 14481, 14524, 14653, 14981, 14998, 16410, 16659, 17000, 17642,
    18267, 19178, 19202, 19964, 20173, 20638, 20728, 20801, 21344, 21460,
    21676, 21732, 21755, 21795, 22374, 22532, 22824, 23585, 24224, 24245,
    24788, 24852, 25061, 25195, 25800, 26143
])
SPECIAL_33_IDS = set([
    975, 4012, 5117, 5941, 6278, 7909, 9320, 9321, 9904, 10380, 11406, 12933,
    14481, 14981, 14998, 16410, 16659, 17000, 17642, 18267, 19178, 20173,
    20638, 20728, 20801, 21344, 22374, 22532, 22824, 24224, 24245, 24788, 25800
])
MIDDLE_39_IDS = ALL_72_IDS - SPECIAL_33_IDS
WAQF_REGEX = r'[ۖۗۘۙۚۛ]'

def split_into_contours(commands):
    contours, curr = [], []
    for cmd in commands:
        if cmd[0] == "M" and curr:
            contours.append(curr); curr = []
        curr.append(cmd)
        if cmd[0] == "Z":
            contours.append(curr); curr = []
    if curr: contours.append(curr)
    return contours

def get_contour_bbox(contour):
    xs, ys = [], []
    for cmd in contour:
        if cmd[0] in ("M", "L"): xs.append(cmd[1]); ys.append(cmd[2])
        elif cmd[0] == "Q": xs.extend([cmd[1], cmd[3]]); ys.extend([cmd[2], cmd[4]])
    if not xs: return 0, 0, 0, 0
    return min(xs), min(ys), max(xs), max(ys)

def strip_waqf_from_pristine(gid, text, cmds):
    if not text or not re.search(WAQF_REGEX, text):
        return cmds
    char = re.search(WAQF_REGEX, text).group(0)
    all_contours = split_into_contours(cmds)
    if len(all_contours) <= 1:
        return cmds
    bboxes = [get_contour_bbox(c) for c in all_contours]
    word_x_min = min(b[0] for b in bboxes)
    word_x_max = max(b[2] for b in bboxes)
    word_w = word_x_max - word_x_min
    waqf_indices = set()

    if gid in SPECIAL_33_IDS:
        baseline_c = [i for i, b in enumerate(bboxes) if b[1] <= 600.0]
        term_left_x = min(bboxes[i][0] for i in baseline_c) if baseline_c else word_x_min
        waqf_zone_right = term_left_x + 900.0
        if char == 'ۚ':
            cand = [i for i, b in enumerate(bboxes) if b[1] >= 750.0 and (b[3]-b[1]) >= 340.0 and (b[2]-b[0]) >= 280.0 and b[0] <= waqf_zone_right]
            if cand:
                cand.sort(key=lambda i: bboxes[i][3], reverse=True)
                j_idx = cand[0]; waqf_indices.add(j_idx)
                jx1, jy1, jx2, jy2 = bboxes[j_idx]
                for i, b in enumerate(bboxes):
                    if i == j_idx: continue
                    cx, cy = (b[0]+b[2])/2.0, (b[1]+b[3])/2.0
                    if (b[2]-b[0]) <= 320.0 and (b[3]-b[1]) <= 320.0 and (jx1-40 <= cx <= jx2+40) and (jy1-40 <= cy <= jy2+40):
                        waqf_indices.add(i); break
        elif char == 'ۖ':
            cand = [i for i, b in enumerate(bboxes) if b[1] >= 650.0 and (b[2]-b[0]) >= 380.0 and (b[3]-b[1]) >= 260.0 and b[0] <= waqf_zone_right]
            if cand:
                cand.sort(key=lambda i: bboxes[i][3], reverse=True)
                s_idx = cand[0]; waqf_indices.add(s_idx)
                sx1, sy1, sx2, sy2 = bboxes[s_idx]
                for i, b in enumerate(bboxes):
                    if i == s_idx: continue
                    cx, cy = (b[0]+b[2])/2.0, (b[1]+b[3])/2.0
                    if (sx1 <= cx <= sx2) and (sy1 <= cy <= sy2): waqf_indices.add(i)
        elif char == 'ۗ':
            cand = [i for i, b in enumerate(bboxes) if b[1] >= 750.0 and (b[2]-b[0]) >= 380.0 and (b[3]-b[1]) >= 380.0 and b[0] <= waqf_zone_right]
            if cand:
                cand.sort(key=lambda i: bboxes[i][3], reverse=True)
                q_idx = cand[0]; waqf_indices.add(q_idx)
                bcx, qy2 = (bboxes[q_idx][0]+bboxes[q_idx][2])/2.0, bboxes[q_idx][3]
                dots = [i for i, b in enumerate(bboxes) if i != q_idx and (b[2]-b[0]) <= 350.0 and (b[3]-b[1]) <= 350.0 and b[1] >= qy2-350.0 and abs((b[0]+b[2])/2.0 - bcx) < 500.0]
                dots.sort(key=lambda i: bboxes[i][3], reverse=True)
                for d in dots[:2]: waqf_indices.add(d)
        elif char == 'ۘ':
            cand = [i for i, b in enumerate(bboxes) if b[1] >= 850.0 and (b[2]-b[0]) <= 600.0 and (b[3]-b[1]) <= 650.0 and b[0] <= waqf_zone_right]
            if cand: cand.sort(key=lambda i: bboxes[i][3], reverse=True); waqf_indices.add(cand[0])
        elif char == 'ۛ':
            dots = [i for i, b in enumerate(bboxes) if (b[2]-b[0]) <= 350.0 and (b[3]-b[1]) <= 350.0 and b[0] <= waqf_zone_right]
            dots.sort(key=lambda i: bboxes[i][3], reverse=True)
            waqf_indices = set(dots[:3])
        if not waqf_indices:
            cand = [i for i, b in enumerate(bboxes) if b[0] <= waqf_zone_right]
            waqf_indices = set([max(cand if cand else range(len(all_contours)), key=lambda i: bboxes[i][3])])

    elif gid in MIDDLE_39_IDS:
        right_limit_x = word_x_min + (0.68 * word_w if word_w > 1200.0 else word_w)
        eligible = []
        for idx, (x1, y1, x2, y2) in enumerate(bboxes):
            w, h, cx = x2-x1, y2-y1, (x1+x2)/2.0
            if (w/max(h, 1.0)) > 1.85 and w > 500.0: continue
            if y1 < 1100.0 or cx > right_limit_x: continue
            if w < 1250.0 and h < 1150.0: eligible.append((idx, y2, y1, cx))
        if eligible:
            eligible.sort(key=lambda item: item[1], reverse=True)
            top_idx, top_y_max, _, top_cx = eligible[0]
            span_y = {'ۛ': 700.0, 'ۘ': 580.0, 'ۗ': 1000.0, 'ۚ': 950.0, 'ۖ': 950.0}.get(char, 750.0)
            max_allowed = {'ۛ': 3, 'ۗ': 3, 'ۘ': 2, 'ۚ': 2, 'ۖ': 2}.get(char, 2)
            waqf_cands = [idx for idx, y2, y1, cx in eligible if y2 >= top_y_max - span_y and abs(cx - top_cx) < 650.0]
            waqf_indices = set(waqf_cands[:max_allowed]); waqf_indices.add(top_idx)

    else:
        left_zone_limit = word_x_min + (0.58 * word_w if word_w > 1200.0 else word_w)
        if char == 'ۚ':
            cands = [i for i, b in enumerate(bboxes) if (b[3]-b[1]) >= 380.0 and (b[2]-b[0]) >= 280.0 and b[1] >= 800.0 and ((b[0]+b[2])/2) <= left_zone_limit]
            if cands:
                cands.sort(key=lambda i: bboxes[i][3], reverse=True)
                j_idx = cands[0]; waqf_indices.add(j_idx)
                jx1, jy1, jx2, jy2 = bboxes[j_idx]
                for i, b in enumerate(bboxes):
                    if i == j_idx: continue
                    cx, cy = (b[0]+b[2])/2.0, (b[1]+b[3])/2.0
                    if (b[2]-b[0]) <= 320.0 and (b[3]-b[1]) <= 320.0 and (jx1-60 <= cx <= jx2+60) and (jy1 <= cy <= jy2):
                        waqf_indices.add(i); break
        elif char == 'ۖ':
            cands = [i for i, b in enumerate(bboxes) if (b[2]-b[0]) >= 400.0 and (b[3]-b[1]) >= 280.0 and b[1] >= 700.0 and ((b[0]+b[2])/2) <= left_zone_limit]
            if cands:
                cands.sort(key=lambda i: bboxes[i][3], reverse=True)
                s_idx = cands[0]; waqf_indices.add(s_idx)
                sx1, sy1, sx2, sy2 = bboxes[s_idx]
                for i, b in enumerate(bboxes):
                    if i == s_idx: continue
                    cx, cy = (b[0]+b[2])/2.0, (b[1]+b[3])/2.0
                    if (sx1 <= cx <= sx2) and (sy1 <= cy <= sy2): waqf_indices.add(i)
        elif char == 'ۗ':
            cands = [i for i, b in enumerate(bboxes) if (b[2]-b[0]) >= 400.0 and (b[3]-b[1]) >= 400.0 and b[1] >= 800.0 and ((b[0]+b[2])/2) <= left_zone_limit]
            if cands:
                cands.sort(key=lambda i: bboxes[i][3], reverse=True)
                q_idx = cands[0]; waqf_indices.add(q_idx)
                bcx, qy2 = (bboxes[q_idx][0]+bboxes[q_idx][2])/2.0, bboxes[q_idx][3]
                for i, b in enumerate(bboxes):
                    if i == q_idx: continue
                    if (b[2]-b[0]) <= 350.0 and (b[3]-b[1]) <= 350.0 and b[1] >= qy2-320.0 and abs((b[0]+b[2])/2.0 - bcx) <= 450.0:
                        waqf_indices.add(i)
        elif char == 'ۛ':
            cands = [i for i, b in enumerate(bboxes) if (b[2]-b[0]) <= 320.0 and (b[3]-b[1]) <= 320.0 and b[1] >= 900.0 and ((b[0]+b[2])/2) <= left_zone_limit]
            if len(cands) >= 3:
                cands.sort(key=lambda i: bboxes[i][3], reverse=True)
                top_cx = (bboxes[cands[0]][0] + bboxes[cands[0]][2])/2.0
                for i in cands:
                    if len(waqf_indices) >= 3: break
                    if abs((bboxes[i][0]+bboxes[i][2])/2.0 - top_cx) <= 450.0: waqf_indices.add(i)
        elif char == 'ۘ':
            cands = [i for i, b in enumerate(bboxes) if (b[2]-b[0]) <= 550.0 and (b[3]-b[1]) <= 550.0 and b[1] >= 850.0 and ((b[0]+b[2])/2) <= left_zone_limit]
            if cands: cands.sort(key=lambda i: bboxes[i][3], reverse=True); waqf_indices.add(cands[0])
        if not waqf_indices:
            waqf_indices.add(max(range(len(all_contours)), key=lambda i: bboxes[i][3]))

    base_c = [c for idx, c in enumerate(all_contours) if idx not in waqf_indices]
    return [cmd for c in base_c for cmd in c]

# =============================================================================
# MOTEUR RDO EXACT (IDENTIQUE À run_rdo_full_quran.py)
# =============================================================================
def normalize_path_commands(commands):
    normalized = []
    for cmd in commands:
        if isinstance(cmd, (list, tuple)):
            normalized.append(list(cmd))
            continue
        if isinstance(cmd, dict):
            t = str(cmd.get("type") or cmd.get("op") or "").upper()
            pts = cmd.get("pts") or cmd.get("points") or cmd.get("values") or []
            if t in ("M", "MOVETO") and pts:
                normalized.append(["M", float(pts[0][0]), float(pts[0][1])])
            elif t in ("L", "LINETO") and pts:
                normalized.append(["L", float(pts[0][0]), float(pts[0][1])])
            elif t in ("Q", "QCURVETO", "QUADTO"):
                if len(pts) >= 2:
                    normalized.append(["Q", float(pts[0][0]), float(pts[0][1]), float(pts[1][0]), float(pts[1][1])])
                elif len(pts) == 1:
                    normalized.append(["L", float(pts[0][0]), float(pts[0][1])])
            elif t in ("Z", "CLOSEPATH", "CLOSE"):
                normalized.append(["Z"])
    return normalized

def sample_subpath_dense(commands, step=5.0):
    pts = []
    curr = np.array([0.0, 0.0], dtype=np.float64)
    start = np.array([0.0, 0.0], dtype=np.float64)
    for cmd in commands:
        op = cmd[0]
        if op == "M":
            curr = np.array([float(cmd[1]), float(cmd[2])], dtype=np.float64)
            start = curr.copy(); pts.append(curr)
        elif op == "L":
            target = np.array([float(cmd[1]), float(cmd[2])], dtype=np.float64)
            dist = np.linalg.norm(target - curr)
            n_steps = max(int(np.ceil(dist / step)), 1)
            for i in range(1, n_steps + 1):
                pts.append(curr + (target - curr) * (i / n_steps))
            curr = target
        elif op == "Q":
            ctrl = np.array([float(cmd[1]), float(cmd[2])], dtype=np.float64)
            target = np.array([float(cmd[3]), float(cmd[4])], dtype=np.float64)
            est_len = (np.linalg.norm(target - curr) + np.linalg.norm(ctrl - curr) + np.linalg.norm(target - ctrl)) * 0.5
            n_steps = max(int(np.ceil(est_len / step)), 2)
            for i in range(1, n_steps + 1):
                t = i / n_steps
                pts.append((1.0 - t)**2 * curr + 2.0 * (1.0 - t) * t * ctrl + (t**2) * target)
            curr = target
        elif op == "Z":
            dist = np.linalg.norm(curr - start)
            if dist > 1e-4:
                n_steps = max(int(np.ceil(dist / step)), 1)
                for i in range(1, n_steps + 1):
                    pts.append(curr + (start - curr) * (i / n_steps))
            curr = start
    return np.array(pts, dtype=np.float64)

def fit_quadratic_bezier_closed_form(pts):
    n = len(pts)
    B0, B2 = pts[0], pts[-1]
    if n <= 2: return B0, (B0 + B2) * 0.5, B2, 0.0, 0
    dists = np.linalg.norm(np.diff(pts, axis=0), axis=1)
    total_dist = np.sum(dists)
    if total_dist < 1e-7: return B0, B0.copy(), B2, 0.0, 0
    t = np.zeros(n, dtype=np.float64)
    t[1:] = np.cumsum(dists) / total_dist
    b = 2.0 * t * (1.0 - t)
    b2_sum = np.sum(b**2)
    if b2_sum < 1e-9:
        B1 = (B0 + B2) * 0.5
    else:
        R = pts - np.outer((1.0 - t)**2, B0) - np.outer(t**2, B2)
        B1 = np.sum(b[:, np.newaxis] * R, axis=0) / b2_sum
    fitted = np.outer((1.0 - t)**2, B0) + np.outer(2.0 * t * (1.0 - t), B1) + np.outer(t**2, B2)
    errors = np.linalg.norm(pts - fitted, axis=1)
    max_idx = int(np.argmax(errors))
    return B0, B1, B2, float(errors[max_idx]), max_idx

def fit_spline_recursive(pts, epsilon, depth=0):
    if len(pts) < 2: return []
    if len(pts) == 2: return [(pts[0], (pts[0] + pts[1]) * 0.5, pts[1])]
    b0, b1, b2, max_err, max_idx = fit_quadratic_bezier_closed_form(pts)
    if max_err <= epsilon or depth >= 10 or max_idx == 0 or max_idx == len(pts) - 1:
        return [(b0, b1, b2)]
    return fit_spline_recursive(pts[:max_idx + 1], epsilon, depth + 1) + fit_spline_recursive(pts[max_idx:], epsilon, depth + 1)

def is_segment_colinear(p0, p1, p2, tol=2.0):
    dx, dy = p2[0] - p0[0], p2[1] - p0[1]
    chord_len = np.hypot(dx, dy)
    if chord_len < 1e-4: return np.hypot(p1[0] - p0[0], p1[1] - p0[1]) < tol
    return (abs(dx * (p1[1] - p0[1]) - dy * (p1[0] - p0[0])) / chord_len) < tol

def count_points(cmds):
    return sum(1 for c in cmds if c[0] in ("L", "Q", "M"))

def get_path_metrics(cmds):
    xs, ys = [], []
    for c in cmds:
        if c[0] in ("M", "L"): xs.append(c[1]); ys.append(c[2])
        elif c[0] == "Q": xs.extend([c[1], c[3]]); ys.extend([c[2], c[4]])
    if not xs: return 0.0, 0.0, 100.0, 100.0
    return (min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0, max(xs) - min(xs), max(ys) - min(ys)

def get_path_bbox(cmds):
    xs, ys = [], []
    for c in cmds:
        if c[0] in ("M", "L"): xs.append(c[1]); ys.append(c[2])
        elif c[0] == "Q": xs.extend([c[1], c[3]]); ys.extend([c[2], c[4]])
    if not xs: return 0.0, 0.0, 100.0, 100.0
    return min(xs), min(ys), max(xs), max(ys)

def render_path_to_mask(cmds, center_x, center_y, canvas_w, canvas_h, scale=0.08):
    mask_img = Image.new("L", (int(canvas_w), int(canvas_h)), 0)
    draw = ImageDraw.Draw(mask_img)
    def to_screen(x, y):
        return (canvas_w / 2.0 + (x - center_x) * scale, canvas_h / 2.0 - (y - center_y) * scale)
    curr_poly, polygons = [], []
    for cmd in cmds:
        if cmd[0] == "M":
            if curr_poly: polygons.append(curr_poly)
            curr_poly = [to_screen(cmd[1], cmd[2])]
        elif cmd[0] == "L": curr_poly.append(to_screen(cmd[1], cmd[2]))
        elif cmd[0] == "Q":
            p0 = curr_poly[-1] if curr_poly else to_screen(cmd[1], cmd[2])
            p1, p2 = to_screen(cmd[1], cmd[2]), to_screen(cmd[3], cmd[4])
            for t in [0.25, 0.5, 0.75, 1.0]:
                qx = (1.0 - t)**2 * p0[0] + 2.0 * (1.0 - t) * t * p1[0] + (t**2) * p2[0]
                qy = (1.0 - t)**2 * p0[1] + 2.0 * (1.0 - t) * t * p1[1] + (t**2) * p2[1]
                curr_poly.append((qx, qy))
        elif cmd[0] == "Z":
            if curr_poly: polygons.append(curr_poly); curr_poly = []
    if curr_poly: polygons.append(curr_poly)
    for poly in polygons:
        if len(poly) >= 3: draw.polygon(poly, fill=255)
    return np.array(mask_img, dtype=bool)

def denoise_custom_params(normalized_cmds, eps_macro, eps_micro, col_tol, angle_deg):
    subpaths, curr = [], []
    for cmd in normalized_cmds:
        if cmd[0] == "M" and curr: subpaths.append(curr); curr = []
        curr.append(cmd)
        if cmd[0] == "Z": subpaths.append(curr); curr = []
    if curr: subpaths.append(curr)
    result = []
    threshold_rad = np.radians(angle_deg)
    for sub in subpaths:
        xs, ys = [], []
        for c in sub:
            if c[0] in ("M", "L"): xs.append(c[1]); ys.append(c[2])
            elif c[0] == "Q": xs.extend([c[1], c[3]]); ys.extend([c[2], c[4]])
        w = max(xs) - min(xs) if xs else 0
        h = max(ys) - min(ys) if ys else 0
        is_micro = (w < 550.0 and h < 550.0)
        chosen_eps = eps_micro if is_micro else eps_macro
        pts = sample_subpath_dense(sub, step=4.0 if is_micro else 5.5)
        n = len(pts)
        if n < 3: result.extend(sub); continue
        window = max(2 if is_micro else 3, int(n / 16))
        angles = np.zeros(n)
        for i in range(window, n - window):
            v1, v2 = pts[i] - pts[i - window], pts[i + window] - pts[i]
            d1, d2 = np.hypot(v1[0], v1[1]), np.hypot(v2[0], v2[1])
            if d1 > 1e-4 and d2 > 1e-4:
                angles[i] = np.arccos(np.clip((v1[0]*v2[0] + v1[1]*v2[1]) / (d1 * d2), -1.0, 1.0))
        corners = [0]
        for i in range(window, n - window):
            if angles[i] >= threshold_rad:
                if angles[i] == np.max(angles[max(0, i - window):min(n, i + window + 1)]):
                    if i not in corners: corners.append(i)
        if (n - 1) not in corners: corners.append(n - 1)
        result.append(["M", float(round(pts[0][0], 1)), float(round(pts[0][1], 1))])
        for c_idx in range(len(corners) - 1):
            curves = fit_spline_recursive(pts[corners[c_idx] : corners[c_idx + 1] + 1], epsilon=chosen_eps)
            for b0, b1, b2 in curves:
                if is_segment_colinear(b0, b1, b2, tol=col_tol):
                    result.append(["L", float(round(b2[0], 1)), float(round(b2[1], 1))])
                else:
                    result.append(["Q", float(round(b1[0], 1)), float(round(b1[1], 1)), float(round(b2[0], 1)), float(round(b2[1], 1))])
        result.append(["Z"])
    return result

# =============================================================================
# SWEEP MULTI-SEUILS EN 1 PASSE
# =============================================================================
def sweep_single_archetype(task):
    gid, base_cmds, thresholds = task
    thresholds_sorted = sorted(thresholds)
    min_T = thresholds_sorted[0]
    max_T = thresholds_sorted[-1]
    orig_pts = count_points(base_cmds)

    best_pts = {t: orig_pts for t in thresholds_sorted}
    best_cmds = {t: base_cmds for t in thresholds_sorted}
    best_dist = {t: 0.0 for t in thresholds_sorted}

    try:
        cx, cy, w_upm, h_upm = get_path_metrics(base_cmds)
        scale = 0.08
        canvas_w = int(w_upm * scale) + 40
        canvas_h = int(h_upm * scale) + 40

        ref_mask = render_path_to_mask(base_cmds, cx, cy, canvas_w, canvas_h, scale=scale)
        ref_area = int(np.sum(ref_mask))
        if ref_area < 50:
            return gid, orig_pts, best_pts, best_cmds, best_dist

        grid_angle = [40.0, 48.0, 56.0]
        grid_colinear = [0.8, 1.4, 2.0, 2.8]
        grid_micro = [4.0, 5.0, 6.0, 7.5]
        grid_macro = [6.0, 8.0, 10.0, 13.0, 17.0, 22.0, 28.0, 35.0, 45.0, 60.0]

        max_admissible = max(max_T, 8.0 / float(ref_area))

        for angle in grid_angle:
            for col_tol in grid_colinear:
                for e_mic in grid_micro:
                    for e_mac in grid_macro:
                        cand_cmds = denoise_custom_params(base_cmds, e_mac, e_mic, col_tol, angle)
                        cand_pts = count_points(cand_cmds)

                        # Pruning strict : ne rejette que si ça n'améliore même pas le seuil le plus bas (7.5%)
                        if cand_pts >= best_pts[min_T]:
                            continue

                        cand_mask = render_path_to_mask(cand_cmds, cx, cy, canvas_w, canvas_h, scale=scale)
                        diff_px = int(np.sum(np.logical_xor(ref_mask, cand_mask)))
                        dist = diff_px / float(ref_area)

                        if dist > max_admissible:
                            break

                        for t in thresholds_sorted:
                            admissible_t = max(t, 8.0 / float(ref_area))
                            if dist <= admissible_t and cand_pts < best_pts[t]:
                                best_pts[t] = cand_pts
                                best_cmds[t] = cand_cmds
                                best_dist[t] = dist

        return gid, orig_pts, best_pts, best_cmds, best_dist
    except Exception:
        return gid, orig_pts, best_pts, best_cmds, best_dist

# =============================================================================
# SIMULATION POIDS BINAIRE .QVEC EXACT
# =============================================================================
def encode_zigzag(n):
    return ((n << 1) ^ (n >> 31)) & 0xFFFFFFFF

def write_varint(buf, val):
    while val >= 0x80:
        buf.append((val & 0x7F) | 0x80)
        val >>= 7
    buf.append(val)

def simulate_qvec_bytes(cmds_list):
    raw_stream = bytearray()
    for cmds in cmds_list:
        bit_buf, bit_cnt = 0, 0
        op_bytes, coord_bytes = bytearray(), bytearray()
        lx, ly = 0, 0

        for c in cmds:
            op = c[0]
            code = 0 if op == "Z" else (1 if op == "M" else (2 if op == "L" else 3))
            bit_buf = (bit_buf << 2) | code
            bit_cnt += 2
            if bit_cnt == 8:
                op_bytes.append(bit_buf); bit_buf = 0; bit_cnt = 0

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
# RENDU SVG PAGE & ZOOM MOTS
# =============================================================================
def cmds_to_svg_d(cmds):
    parts = []
    for c in cmds:
        op = c[0]
        if op == "M": parts.append(f"M {c[1]:.1f} {c[2]:.1f}")
        elif op == "L": parts.append(f"L {c[1]:.1f} {c[2]:.1f}")
        elif op == "Q": parts.append(f"Q {c[1]:.1f} {c[2]:.1f} {c[3]:.1f} {c[4]:.1f}")
        elif op == "Z": parts.append("Z")
    return " ".join(parts)

def build_page_svg_elements(page_words, glyph_d_map, waqf_d_map):
    lines = {}
    for w in page_words:
        lines.setdefault(w['line'], []).append(w)
    max_nat_w = max(sum(w['adv'] for w in wl) + max(0, len(wl)-1)*450.0 for wl in lines.values())
    col_w = max(max_nat_w, 24000.0)
    center_x = col_w / 2.0
    baseline = 4500.0
    els = []
    for lno in sorted(lines.keys()):
        wlist = lines[lno]
        tot = sum(w['adv'] for w in wlist)
        k = len(wlist)
        nat = tot + max(0, k - 1) * 450.0
        should_center = (k <= 3 or nat < 0.88 * col_w)
        if should_center:
            gap = 450.0 if k > 1 else 0.0
            curr_x = center_x + (tot + max(0, k - 1) * gap) / 2.0
        else:
            rem = col_w - tot
            gap = rem / (k - 1) if (rem > 0 and k > 1) else 250.0
            curr_x = col_w
        for w in wlist:
            curr_x -= w['adv']
            d = glyph_d_map.get(w['gid'], "")
            if d:
                els.append(f'<g transform="translate({curr_x:.1f},{baseline:.1f}) scale(1,-1)"><path d="{d}" fill="currentColor" fill-rule="evenodd"/></g>')
            if w['waqf_code'] > 0 and w['waqf_code'] in waqf_d_map:
                sx, sy = curr_x + w['ax'], baseline - w['ay']
                els.append(f'<g transform="translate({sx:.1f},{sy:.1f}) scale(1,-1)"><path d="{waqf_d_map[w["waqf_code"]]}" fill="currentColor" fill-rule="evenodd"/></g>')
            curr_x -= gap
        baseline += 4600.0 if (should_center and k <= 3) else 3850.0
    viewbox = f"-1500 0 {col_w + 3000:.1f} {baseline + 2000:.1f}"
    return viewbox, "".join(els)

# =============================================================================
# MAIN
# =============================================================================
def main():
    parser = argparse.ArgumentParser(description="Test comparatif multi-seuils RDO (7.5%% à 11.0%%) en 1 passe")
    parser.add_argument("--page", type=int, default=250, help="Numéro de page (défaut: 250)")
    parser.add_argument("--thresholds", type=float, nargs="+", default=DEFAULT_THRESHOLDS, help="Liste des seuils ex: 0.075 0.08 0.085")
    args = parser.parse_args()

    page_num = args.page
    thresholds = sorted(args.thresholds)

    print("=" * 95)
    print(f" 🔬 BENCHMARK MULTI-SEUILS RDO EN 1 PASSE — PAGE {page_num}")
    print(f" Seuils testés : {', '.join(f'{t*100:.1f}%' for t in thresholds)}")
    print(" 100% LECTURE SEULE | Source vierge (0%) restaurée depuis qcf_optimized.db")
    print("=" * 95)

    if not os.path.exists(DB_3L) or not os.path.exists(DB_OPT):
        print("❌ Erreur : qcf_tol_3levels.db et qcf_optimized.db doivent être dans le dossier.")
        return

    # 1. Lecture layout Page 250 + Waqfs depuis qcf_tol_3levels.db
    conn3 = sqlite3.connect(DB_3L)
    cur3 = conn3.cursor()
    total_db_archetypes = cur3.execute("SELECT COUNT(*) FROM archetype_glyphs;").fetchone()[0]

    waqf_d_map = {}
    if cur3.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='waqf_glyphs';").fetchone():
        for code, pj in cur3.execute("SELECT waqf_code, path_commands FROM waqf_glyphs;").fetchall():
            waqf_d_map[code] = cmds_to_svg_d(normalize_path_commands(json.loads(pj)))

    has_lw = cur3.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='layout_waqfs';").fetchone() is not None
    query = """
        SELECT m.word_id, m.line_number, m.word_position, m.archetype_id, a.advance_width,
               {wc}
        FROM mushaf_layout_optimized m
        JOIN archetype_glyphs a ON m.archetype_id = a.archetype_id
        {wj}
        WHERE m.page_number = ?
        ORDER BY m.line_number ASC, m.word_position ASC;
    """.format(
        wc="COALESCE(w.waqf_code, 0), COALESCE(w.anchor_x, 0.0), COALESCE(w.anchor_y, 0.0)" if has_lw else "0, 0.0, 0.0",
        wj="LEFT JOIN layout_waqfs w ON m.word_id = w.word_id" if has_lw else ""
    )
    layout_rows = cur3.execute(query, (page_num,)).fetchall()
    conn3.close()

    page_words = []
    unique_gids = []
    seen_gids = set()
    for wid, lno, pos, gid, adv, wc, ax, ay in layout_rows:
        page_words.append({'wid': wid, 'line': lno, 'pos': pos, 'gid': gid, 'adv': adv or 1200.0, 'waqf_code': wc, 'ax': ax, 'ay': ay})
        if gid not in seen_gids:
            seen_gids.add(gid)
            unique_gids.append(gid)

    # 2. Récupération des courbes VIERGES (0% pré-RDO) depuis qcf_optimized.db
    conn_opt = sqlite3.connect(DB_OPT)
    cur_opt = conn_opt.cursor()
    placeholders = ",".join("?" for _ in unique_gids)
    cur_opt.execute(f"SELECT archetype_id, text_content, optimized_path_commands FROM archetype_glyphs WHERE archetype_id IN ({placeholders});", unique_gids)

    pristine_glyphs = {}
    pristine_texts = {}
    for gid, txt, pj in cur_opt.fetchall():
        cmds = normalize_path_commands(json.loads(pj))
        pristine_glyphs[gid] = strip_waqf_from_pristine(gid, txt, cmds)
        pristine_texts[gid] = re.sub(WAQF_REGEX, '', txt or "")
    conn_opt.close()

    total_orig_pts_unique = sum(count_points(pristine_glyphs[g]) for g in unique_gids)
    total_orig_pts_page = sum(count_points(pristine_glyphs[w['gid']]) for w in page_words)
    print(f"-> Page {page_num} : {len(page_words)} mots ({len(unique_gids)} archétypes uniques).")
    print(f"-> Baseline vierge (0% pré-RDO) vérifiée : {total_orig_pts_page:,} pts sur la page ({total_orig_pts_unique:,} pts uniques).")

    # 3. Sweep en parallèle sur tous les cœurs CPU
    num_workers = max(1, min((os.cpu_count() or 4) - 1, len(unique_gids)))
    tasks = [(gid, pristine_glyphs[gid], thresholds) for gid in unique_gids]
    print(f"-> Lancement du Sweep sur {num_workers} cœurs CPU (1 seule passe pour les {len(thresholds)} seuils)...\n")

    t0 = time.time()
    all_results = {}  # gid -> (orig_pts, best_pts_dict, best_cmds_dict, best_dist_dict)
    with multiprocessing.Pool(processes=num_workers) as pool:
        for idx, res in enumerate(pool.imap_unordered(sweep_single_archetype, tasks, chunksize=2)):
            gid, orig_pts, b_pts, b_cmds, b_dist = res
            all_results[gid] = (orig_pts, b_pts, b_cmds, b_dist)
            elapsed = time.time() - t0
            done = idx + 1
            rate = done / max(elapsed, 0.01)
            rem_min = ((len(tasks) - done) / rate) / 60.0
            print(f"   [{done:3d}/{len(tasks)}] Vitesse: {rate:.2f} arch/s | Reste estimé: ~{rem_min:.1f} min   ", end="\r", flush=True)

    total_time = time.time() - t0
    print("\n" + "─" * 95)
    print(f"✔ Sweep terminé en {total_time/60:.1f} minutes !\n")

    # 4. Synthèse chiffrée & Simulations .qvec par seuil
    levels = [0.0] + thresholds
    stats_by_level = {}
    svg_els_by_level = {}
    viewbox = ""

    for lvl in levels:
        if lvl == 0.0:
            glyph_map = {g: pristine_glyphs[g] for g in unique_gids}
            avg_dist = 0.0
        else:
            glyph_map = {g: all_results[g][2][lvl] for g in unique_gids}
            avg_dist = (sum(all_results[g][3][lvl] for g in unique_gids) / len(unique_gids)) * 100.0

        pts_page = sum(count_points(glyph_map[w['gid']]) for w in page_words)
        pts_uniq = sum(count_points(glyph_map[g]) for g in unique_gids)
        gain_pct = ((pts_page - total_orig_pts_page) / total_orig_pts_page) * 100.0

        raw_b, comp_b = simulate_qvec_bytes([glyph_map[g] for g in unique_gids])
        scale_factor = total_db_archetypes / len(unique_gids)
        comp_b_est = comp_b if HAS_ZSTD else comp_b * 0.88
        proj_qvec_mb = (comp_b_est * scale_factor) / 1_048_576.0 + 0.74

        d_map = {g: cmds_to_svg_d(glyph_map[g]) for g in unique_gids}
        vb, els = build_page_svg_elements(page_words, d_map, waqf_d_map)
        viewbox = vb
        svg_els_by_level[lvl] = els
        stats_by_level[lvl] = {
            'pts_page': pts_page, 'pts_uniq': pts_uniq,
            'gain_pct': gain_pct, 'avg_dist': avg_dist,
            'proj_mb': proj_qvec_mb, 'glyph_map': glyph_map, 'd_map': d_map
        }

    print("=" * 95)
    print(f" 📊 TABLEAU COMPARATIF DES SEUILS — PAGE {page_num}")
    print("=" * 95)
    print(f" {'Seuil RDO':<14} | {'Pts Page':>10} | {'Gain Pts':>9} | {'Dist. Moy.':>10} | {'Proj. .qvec':>12}")
    print("─" * 95)
    for lvl in levels:
        s = stats_by_level[lvl]
        lbl = "0.0% (Vierge)" if lvl == 0.0 else f"{lvl*100:.1f}%"
        print(f" {lbl:<14} | {s['pts_page']:>10,} | {s['gain_pct']:>+8.1f}% | {s['avg_dist']:>9.2f}% | {s['proj_mb']:>9.2f} Mo")
    print("=" * 95)

    # 5. Sélection automatique des 6 mots les plus complexes pour la Loupe Zoom x5
    top_gids = sorted(unique_gids, key=lambda g: count_points(pristine_glyphs[g]), reverse=True)[:6]
    zoom_rows_html = []
    for gid in top_gids:
        x1, y1, x2, y2 = get_path_bbox(pristine_glyphs[gid])
        pad = 150.0
        w_vb = f"{x1 - pad:.1f} {-y2 - pad:.1f} {(x2 - x1) + 2*pad:.1f} {(y2 - y1) + 2*pad:.1f}"
        d_orig = stats_by_level[0.0]['d_map'][gid]
        txt_lbl = pristine_texts.get(gid, f"#{gid}")

        cells = []
        for lvl in levels:
            d_lvl = stats_by_level[lvl]['d_map'][gid]
            pts_l = count_points(stats_by_level[lvl]['glyph_map'][gid])
            pts_0 = count_points(pristine_glyphs[gid])
            gp = ((pts_l - pts_0) / pts_0 * 100.0) if pts_0 > 0 else 0.0
            lbl = "0% (Pur)" if lvl == 0.0 else f"{lvl*100:.1f}%"
            ghost = f'<path class="ghost-layer" d="{d_orig}" fill="#ef4444" fill-opacity="0.45" fill-rule="evenodd"/>' if lvl > 0.0 else ""
            cells.append(f"""
                <div class="zoom-cell">
                    <div class="z-head"><strong>{lbl}</strong><span>{pts_l} pts ({gp:+.0f}%)</span></div>
                    <div class="z-svg">
                        <svg viewBox="{w_vb}">
                            <g transform="scale(1,-1)">
                                {ghost}
                                <path d="{d_lvl}" fill="#111" fill-rule="evenodd"/>
                            </g>
                        </svg>
                    </div>
                </div>""")
        zoom_rows_html.append(f"""
        <div class="word-block">
            <div class="word-title">Mot témoin : <span class="ar">{txt_lbl}</span> (Archétype #{gid} — {count_points(pristine_glyphs[gid])} pts d'origine)</div>
            <div class="zoom-row">{''.join(cells)}</div>
        </div>""")

    # 6. Génération du HTML interactif complet
    table_rows_html = []
    btns_html = []
    layers_js_obj = {}
    for lvl in levels:
        s = stats_by_level[lvl]
        key = "0" if lvl == 0.0 else f"{lvl*100:.1f}"
        lbl = "0% (Original Pur)" if lvl == 0.0 else f"{lvl*100:.1f}%"
        table_rows_html.append(f"""
            <tr>
                <td><strong>{lbl}</strong></td>
                <td>{s['pts_page']:,}</td>
                <td style="color:#22c55e;"><strong>{s['gain_pct']:+.1f}%</strong></td>
                <td>{s['avg_dist']:.2f}%</td>
                <td><strong>{s['proj_mb']:.2f} Mo</strong></td>
            </tr>""")
        if lvl > 0.0:
            active = "active" if abs(lvl - 0.085) < 0.001 else ""
            btns_html.append(f'<button class="lvl-btn {active}" onclick="selectLevel(\'{key}\', this)">{lvl*100:.1f}% <small>({s["proj_mb"]:.2f} Mo)</small></button>')
        layers_js_obj[key] = {
            "els": svg_els_by_level[lvl],
            "label": f"{lbl} — {s['pts_page']:,} pts ({s['gain_pct']:+.1f}%) | Proj: {s['proj_mb']:.2f} Mo"
        }

    default_key = "8.5" if "8.5" in layers_js_obj else (f"{thresholds[0]*100:.1f}")
    html_out = f"""<!DOCTYPE html>
<html lang="fr">
<head>
    <meta charset="UTF-8">
    <title>Q-Vector | Comparateur Fin 7.5% à 11.0% — Page {page_num}</title>
    <style>
        body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: #0b1120; color: #f8fafc; margin: 0; padding: 20px; }}
        h1, h2 {{ color: #38bdf8; margin-top: 0; }}
        .summary-table {{ width: 100%; border-collapse: collapse; background: #1e293b; border-radius: 10px; overflow: hidden; margin-bottom: 24px; font-size: 14px; }}
        .summary-table th, .summary-table td {{ padding: 10px 16px; border-bottom: 1px solid #334155; text-align: left; }}
        .summary-table th {{ background: #162032; color: #94a3b8; font-size: 12px; text-transform: uppercase; }}
        .controls {{ background: #1e293b; padding: 16px; border-radius: 10px; border: 1px solid #334155; margin-bottom: 20px; position: sticky; top: 10px; z-index: 50; display: flex; flex-wrap: wrap; gap: 10px; align-items: center; justify-content: space-between; }}
        .lvl-btn {{ background: #0f172a; color: #cbd5e1; border: 1px solid #334155; padding: 8px 14px; border-radius: 6px; cursor: pointer; font-weight: bold; }}
        .lvl-btn.active {{ background: #38bdf8; color: #0b1120; border-color: #38bdf8; }}
        .split-page {{ display: grid; grid-template-columns: 1fr 1fr; gap: 20px; margin-bottom: 36px; }}
        .page-card {{ background: #fdfbf7; border-radius: 12px; overflow: hidden; border: 2px solid #334155; }}
        .page-bar {{ background: #162032; color: #f8fafc; padding: 10px 16px; font-size: 13px; font-weight: bold; display: flex; justify-content: space-between; }}
        .svg-scroll {{ overflow: auto; max-height: 78vh; padding: 16px; }}
        .svg-scroll svg {{ width: 100%; height: auto; display: block; transform-origin: top right; transition: width 0.15s; }}
        .word-block {{ background: #1e293b; border: 1px solid #334155; border-radius: 10px; padding: 14px; margin-bottom: 18px; }}
        .word-title {{ font-size: 14px; margin-bottom: 10px; color: #e2e8f0; }}
        .ar {{ font-size: 22px; color: #38bdf8; margin: 0 8px; }}
        .zoom-row {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(145px, 1fr)); gap: 10px; }}
        .zoom-cell {{ background: #0f172a; border: 1px solid #334155; border-radius: 8px; overflow: hidden; }}
        .z-head {{ padding: 6px 8px; font-size: 11px; display: flex; justify-content: space-between; background: #162032; color: #94a3b8; }}
        .z-head strong {{ color: #fff; }}
        .z-svg {{ background: #fdfbf7; padding: 6px; height: 110px; display: flex; align-items: center; justify-content: center; }}
        .z-svg svg {{ max-width: 100%; max-height: 100%; }}
        body.hide-ghost .ghost-layer {{ display: none; }}
    </style>
</head>
<body class="hide-ghost">
    <h1>🔬 BENCHMARK FIN DES SEUILS RDO (7.5% À 11.0%) — PAGE {page_num}</h1>
    <table class="summary-table">
        <thead><tr><th>Seuil RDO</th><th>Points Page {page_num}</th><th>Allègement Points</th><th>Distorsion Moy.</th><th>Poids .qvec Projeté (604 pages)</th></tr></thead>
        <tbody>{''.join(table_rows_html)}</tbody>
    </table>

    <h2>🔍 Loupe Chirurgicale (6 mots complexes côte-à-côte)</h2>
    <div style="margin-bottom: 14px;">
        <label style="cursor:pointer; background:#1e293b; padding:8px 14px; border-radius:8px; border:1px solid #334155; font-size:13px;">
            <input type="checkbox" onchange="document.body.classList.toggle('hide-ghost', !this.checked)">
            Superposer le tracé Original 0% en <strong>rouge</strong> derrière (révèle instantanément le moindre écart)
        </label>
    </div>
    {''.join(zoom_rows_html)}

    <h2>📖 Comparateur Pleine Page (Original 0% vs Seuil choisi)</h2>
    <div class="controls">
        <div style="display:flex; flex-wrap:wrap; gap:6px; align-items:center;">
            <span style="font-size:13px; color:#94a3b8; margin-right:6px;">Seuil à droite :</span>
            {''.join(btns_html)}
        </div>
        <div style="display:flex; gap:8px; align-items:center; font-size:13px;">
            <label><input type="checkbox" id="diffMode" onchange="updateRightPage()"> Superposer 0% rouge</label>
            <span style="color:#94a3b8;">Zoom :</span>
            <button class="lvl-btn" onclick="setZoom(100)">100%</button>
            <button class="lvl-btn" onclick="setZoom(200)">200%</button>
            <button class="lvl-btn" onclick="setZoom(350)">350%</button>
        </div>
    </div>

    <div class="split-page">
        <div class="page-card">
            <div class="page-bar"><span>GAUCHE : {layers_js_obj['0']['label']}</span></div>
            <div class="svg-scroll" id="scrollL" onscroll="syncScroll(this, 'scrollR')">
                <svg id="svgL" viewBox="{viewbox}" style="color:#111;">{layers_js_obj['0']['els']}</svg>
            </div>
        </div>
        <div class="page-card">
            <div class="page-bar"><span id="labelR">DROITE : {layers_js_obj[default_key]['label']}</span></div>
            <div class="svg-scroll" id="scrollR" onscroll="syncScroll(this, 'scrollL')">
                <svg id="svgR" viewBox="{viewbox}">
                    <g id="ghostPage" style="color:rgba(239,68,68,0.45); display:none;">{layers_js_obj['0']['els']}</g>
                    <g id="activePage" style="color:#111;">{layers_js_obj[default_key]['els']}</g>
                </svg>
            </div>
        </div>
    </div>

    <script>
        const LAYERS = {json.dumps(layers_js_obj)};
        let currentKey = "{default_key}";
        let isSyncing = false;

        function selectLevel(key, btn) {{
            currentKey = key;
            document.querySelectorAll('.controls .lvl-btn').forEach(b => {{
                if (b.textContent.includes('%') && !b.textContent.startsWith('100') && !b.textContent.startsWith('200') && !b.textContent.startsWith('350')) {{
                    b.classList.remove('active');
                }}
            }});
            btn.classList.add('active');
            updateRightPage();
        }}

        function updateRightPage() {{
            const data = LAYERS[currentKey];
            document.getElementById('labelR').textContent = "DROITE : " + data.label;
            document.getElementById('activePage').innerHTML = data.els;
            const diffOn = document.getElementById('diffMode').checked;
            document.getElementById('ghostPage').style.display = diffOn ? 'inline' : 'none';
        }}

        function setZoom(pct) {{
            document.getElementById('svgL').style.width = pct + '%';
            document.getElementById('svgR').style.width = pct + '%';
        }}

        function syncScroll(src, targetId) {{
            if (isSyncing) return;
            isSyncing = true;
            const tgt = document.getElementById(targetId);
            tgt.scrollTop = src.scrollTop;
            tgt.scrollLeft = src.scrollLeft;
            setTimeout(() => isSyncing = false, 10);
        }}
    </script>
</body>
</html>"""

    out_html = os.path.join(SCRIPT_DIR, f"rdo_sweep_page_{page_num:03d}.html")
    with open(out_html, "w", encoding="utf-8") as f:
        f.write(html_out)
    print(f"\n👉 Ouvre le comparateur dans ton navigateur : {os.path.basename(out_html)}")

if __name__ == "__main__":
    main()