"""
audit_geometric_ablation.py - Étude d'Ablation Géométrique (Chamfer, HD95, IoU 192x192)
Projet Q-Vector.

Sépare rigoureusement :
  - Track A : Impact pur du RDO 11% + VarInt (25 707 archétypes : qcf_optimized 0% vs .qvec)
  - Track B : Pipeline complet End-to-End (84 109 mots : QCF V4 brut vs .qvec avec Waqfs)

Exprime toutes les erreurs en UPM (2048) et en pixels écran mobile réels.
Empreinte RAM < 300 Mo | Zéro dépendance hors NumPy, Pillow, SQLite.
"""

import os
import re
import sys
import json
import time
import struct
import sqlite3
import argparse
import multiprocessing
import numpy as np
from PIL import Image, ImageDraw

try:
    from compression import zstd as std_zstd
    def zstd_decompress(data):
        return std_zstd.decompress(data)
except ImportError:
    import zstandard as ext_zstd
    def zstd_decompress(data):
        return ext_zstd.ZstdDecompressor().decompress(data)

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

def find_file(filename):
    for p in [
        os.path.join(SCRIPT_DIR, "..", filename),
        os.path.join(SCRIPT_DIR, filename),
    ]:
        if os.path.exists(p):
            return os.path.abspath(p)
    return os.path.join(SCRIPT_DIR, "..", filename)

# =============================================================================
# 1. CHIRURGIE WAQF (POUR RECONSTRUIRE LE 0% VIERGE EXACT DANS TRACK A)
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

def split_subpaths(cmds):
    subs, curr = [], []
    for c in cmds:
        if c[0] == "M" and curr:
            subs.append(curr); curr = []
        curr.append(c)
        if c[0] == "Z":
            subs.append(curr); curr = []
    if curr: subs.append(curr)
    return subs

def get_bbox(cmds):
    xs, ys = [], []
    for c in cmds:
        op = c[0]
        if op in ("M", "L"): xs.append(c[1]); ys.append(c[2])
        elif op == "Q": xs.extend([c[1], c[3]]); ys.extend([c[2], c[4]])
        elif op == "C": xs.extend([c[1], c[3], c[5]]); ys.extend([c[2], c[4], c[6]])
    return (min(xs), min(ys), max(xs), max(ys)) if xs else (0.0, 0.0, 0.0, 0.0)

def strip_waqf_from_pristine(gid, text, cmds):
    if not text or not re.search(WAQF_REGEX, text):
        return cmds
    char = re.search(WAQF_REGEX, text).group(0)
    all_c = split_subpaths(cmds)
    if len(all_c) <= 1: return cmds
    bboxes = [get_bbox(c) for c in all_c]
    wx1, wx2 = min(b[0] for b in bboxes), max(b[2] for b in bboxes)
    ww = wx2 - wx1
    wi = set()

    if gid in SPECIAL_33_IDS:
        bc = [i for i, b in enumerate(bboxes) if b[1] <= 600.0]
        tlx = min(bboxes[i][0] for i in bc) if bc else wx1
        wzr = tlx + 900.0
        if char == 'ۚ':
            cd = [i for i, b in enumerate(bboxes) if b[1]>=750 and (b[3]-b[1])>=340 and (b[2]-b[0])>=280 and b[0]<=wzr]
            if cd:
                cd.sort(key=lambda i: bboxes[i][3], reverse=True); j=cd[0]; wi.add(j); jx1,jy1,jx2,jy2=bboxes[j]
                for i,b in enumerate(bboxes):
                    if i!=j and (b[2]-b[0])<=320 and (b[3]-b[1])<=320 and (jx1-40<=(b[0]+b[2])/2<=jx2+40) and (jy1-40<=(b[1]+b[3])/2<=jy2+40): wi.add(i); break
        elif char == 'ۖ':
            cd = [i for i,b in enumerate(bboxes) if b[1]>=650 and (b[2]-b[0])>=380 and (b[3]-b[1])>=260 and b[0]<=wzr]
            if cd:
                cd.sort(key=lambda i: bboxes[i][3], reverse=True); s=cd[0]; wi.add(s); sx1,sy1,sx2,sy2=bboxes[s]
                for i,b in enumerate(bboxes):
                    if i!=s and sx1<=(b[0]+b[2])/2<=sx2 and sy1<=(b[1]+b[3])/2<=sy2: wi.add(i)
        elif char == 'ۗ':
            cd = [i for i,b in enumerate(bboxes) if b[1]>=750 and (b[2]-b[0])>=380 and (b[3]-b[1])>=380 and b[0]<=wzr]
            if cd:
                cd.sort(key=lambda i: bboxes[i][3], reverse=True); q=cd[0]; wi.add(q); bcx=(bboxes[q][0]+bboxes[q][2])/2; qy2=bboxes[q][3]
                dots = [i for i,b in enumerate(bboxes) if i!=q and (b[2]-b[0])<=350 and (b[3]-b[1])<=350 and b[1]>=qy2-350 and abs((b[0]+b[2])/2-bcx)<500]
                dots.sort(key=lambda i: bboxes[i][3], reverse=True)
                for d in dots[:2]: wi.add(d)
        elif char == 'ۘ':
            cd = [i for i,b in enumerate(bboxes) if b[1]>=850 and (b[2]-b[0])<=600 and (b[3]-b[1])<=650 and b[0]<=wzr]
            if cd: cd.sort(key=lambda i: bboxes[i][3], reverse=True); wi.add(cd[0])
        elif char == 'ۛ':
            dots = [i for i,b in enumerate(bboxes) if (b[2]-b[0])<=350 and (b[3]-b[1])<=350 and b[0]<=wzr]
            dots.sort(key=lambda i: bboxes[i][3], reverse=True); wi = set(dots[:3])
        if not wi:
            cd = [i for i,b in enumerate(bboxes) if b[0]<=wzr]
            wi = set([max(cd if cd else range(len(all_c)), key=lambda i: bboxes[i][3])])
    elif gid in MIDDLE_39_IDS:
        rlx = wx1 + (0.68 * ww if ww > 1200 else ww)
        el = [(i,b[3],b[1],(b[0]+b[2])/2) for i,b in enumerate(bboxes) if not ((b[2]-b[0])/max(b[3]-b[1],1)>1.85 and (b[2]-b[0])>500) and b[1]>=1100 and (b[0]+b[2])/2<=rlx and (b[2]-b[0])<1250 and (b[3]-b[1])<1150]
        if el:
            el.sort(key=lambda it: it[1], reverse=True); ti, tym, _, tcx = el[0]
            sy = {'ۛ':700,'ۘ':580,'ۗ':1000,'ۚ':950,'ۖ':950}.get(char,750)
            ma = {'ۛ':3,'ۗ':3,'ۘ':2,'ۚ':2,'ۖ':2}.get(char,2)
            wi = set([i for i,y2,y1,cx in el if y2>=tym-sy and abs(cx-tcx)<650][:ma]); wi.add(ti)
    else:
        lzl = wx1 + (0.58 * ww if ww > 1200 else ww)
        if char == 'ۚ':
            cd = [i for i,b in enumerate(bboxes) if (b[3]-b[1])>=380 and (b[2]-b[0])>=280 and b[1]>=800 and (b[0]+b[2])/2<=lzl]
            if cd:
                cd.sort(key=lambda i: bboxes[i][3], reverse=True); j=cd[0]; wi.add(j); jx1,jy1,jx2,jy2=bboxes[j]
                for i,b in enumerate(bboxes):
                    if i!=j and (b[2]-b[0])<=320 and (b[3]-b[1])<=320 and jx1-60<=(b[0]+b[2])/2<=jx2+60 and jy1<=(b[1]+b[3])/2<=jy2: wi.add(i); break
        elif char == 'ۖ':
            cd = [i for i,b in enumerate(bboxes) if (b[2]-b[0])>=400 and (b[3]-b[1])>=280 and b[1]>=700 and (b[0]+b[2])/2<=lzl]
            if cd:
                cd.sort(key=lambda i: bboxes[i][3], reverse=True); s=cd[0]; wi.add(s); sx1,sy1,sx2,sy2=bboxes[s]
                for i,b in enumerate(bboxes):
                    if i!=s and sx1<=(b[0]+b[2])/2<=sx2 and sy1<=(b[1]+b[3])/2<=sy2: wi.add(i)
        elif char == 'ۗ':
            cd = [i for i,b in enumerate(bboxes) if (b[2]-b[0])>=400 and (b[3]-b[1])>=400 and b[1]>=800 and (b[0]+b[2])/2<=lzl]
            if cd:
                cd.sort(key=lambda i: bboxes[i][3], reverse=True); q=cd[0]; wi.add(q); bcx=(bboxes[q][0]+bboxes[q][2])/2; qy2=bboxes[q][3]
                for i,b in enumerate(bboxes):
                    if i!=q and (b[2]-b[0])<=350 and (b[3]-b[1])<=350 and b[1]>=qy2-320 and abs((b[0]+b[2])/2-bcx)<=450: wi.add(i)
        elif char == 'ۛ':
            cd = [i for i,b in enumerate(bboxes) if (b[2]-b[0])<=320 and (b[3]-b[1])<=320 and b[1]>=900 and (b[0]+b[2])/2<=lzl]
            if len(cd)>=3:
                cd.sort(key=lambda i: bboxes[i][3], reverse=True); tcx=(bboxes[cd[0]][0]+bboxes[cd[0]][2])/2
                for i in cd:
                    if len(wi)>=3: break
                    if abs((bboxes[i][0]+bboxes[i][2])/2-tcx)<=450: wi.add(i)
        elif char == 'ۘ':
            cd = [i for i,b in enumerate(bboxes) if (b[2]-b[0])<=550 and (b[3]-b[1])<=550 and b[1]>=850 and (b[0]+b[2])/2<=lzl]
            if cd: cd.sort(key=lambda i: bboxes[i][3], reverse=True); wi.add(cd[0])
        if not wi: wi.add(max(range(len(all_c)), key=lambda i: bboxes[i][3]))

    return [cmd for idx, c in enumerate(all_c) if idx not in wi for cmd in c]

# =============================================================================
# 2. DÉCODEUR QVEC & NORMALISATION
# =============================================================================
def decode_zigzag(n):
    return (n >> 1) ^ -(n & 1)

def decode_raw_stream(opcodes, coords):
    c_idx, c_len = 0, len(coords)
    lx, ly, last_op = 0, 0, -1
    cmds = []
    def read_vi():
        nonlocal c_idx
        res, shift = 0, 0
        while c_idx < c_len:
            b = coords[c_idx]; c_idx += 1
            res |= (b & 0x7F) << shift
            if not (b & 0x80): break
            shift += 7
        return res
    for byte in opcodes:
        for shift in (6, 4, 2, 0):
            op = (byte >> shift) & 0x03
            if op == 1:
                lx += decode_zigzag(read_vi()); ly += decode_zigzag(read_vi())
                cmds.append(("M", float(lx), float(ly))); last_op = 1
            elif op == 2:
                lx += decode_zigzag(read_vi()); ly += decode_zigzag(read_vi())
                cmds.append(("L", float(lx), float(ly))); last_op = 2
            elif op == 3:
                cx = lx + decode_zigzag(read_vi()); cy = ly + decode_zigzag(read_vi())
                lx = cx + decode_zigzag(read_vi()); ly = cy + decode_zigzag(read_vi())
                cmds.append(("Q", float(cx), float(cy), float(lx), float(ly))); last_op = 3
            elif op == 0 and last_op in (1, 2, 3):
                cmds.append(("Z",)); last_op = 0
    return cmds

def load_qvec(qvec_path):
    with open(qvec_path, "rb") as f:
        data = f.read()
    version, total_pages = struct.unpack_from("<HH", data, 4)
    if version == 6:
        total_arch, total_words, total_waqfs, _ = struct.unpack_from("<IIII", data, 8)
        p_idx_off, g_idx_off, wg_off, geom_off, lk_off, lay_off = struct.unpack_from("<IIIIII", data, 28)
        comp_geom_sz = struct.unpack_from("<I", data, 52)[0]
    else:
        total_arch, total_words, total_waqfs = struct.unpack_from("<III", data, 8)
        p_idx_off, g_idx_off, wg_off, geom_off, lay_off = struct.unpack_from("<IIIII", data, 24)
        comp_geom_sz = struct.unpack_from("<I", data, 44)[0]

    glyph_offsets = struct.unpack_from(f"<{total_arch}I", data, g_idx_off)
    waqf_glyphs = {}
    wc = wg_off
    for code in range(1, 6):
        op_len = struct.unpack_from("<H", data, wc)[0]; wc += 2
        opcodes = data[wc : wc + op_len]; wc += op_len
        cd_len = struct.unpack_from("<H", data, wc)[0]; wc += 2
        coords = data[wc : wc + cd_len]; wc += cd_len
        waqf_glyphs[code] = decode_raw_stream(opcodes, coords)

    geom = zstd_decompress(data[geom_off : geom_off + comp_geom_sz])
    archetypes = []
    geom_len = len(geom)
    for i in range(total_arch):
        off = glyph_offsets[i]
        op_len = struct.unpack_from("<H", geom, off + 2)[0]
        opcodes = geom[off + 4 : off + 4 + op_len]
        end_off = glyph_offsets[i + 1] if (i + 1 < total_arch) else geom_len
        archetypes.append(decode_raw_stream(opcodes, geom[off + 4 + op_len : end_off]))

    pages_layout = {}
    for p in range(1, total_pages + 1):
        f_off, w_cnt, _, _ = struct.unpack_from("<IHBB", data, p_idx_off + (p - 1) * 8)
        base = lay_off + f_off
        items = []
        for idx in range(w_cnt):
            arch_id, meta, ax, ay = struct.unpack_from("<HHhh", data, base + idx * 8)
            items.append((meta & 0x0F, (meta >> 4) & 0x3F, arch_id, (meta >> 10) & 0x07, float(ax), float(ay)))
        pages_layout[p] = items
    return archetypes, waqf_glyphs, pages_layout

def normalize_json_cmds(raw_json):
    data = json.loads(raw_json)
    out = []
    for c in data:
        if isinstance(c, (list, tuple)):
            op = c[0]
            if op in ("M", "L"): out.append((op, float(c[1]), float(c[2])))
            elif op == "Q": out.append(("Q", float(c[1]), float(c[2]), float(c[3]), float(c[4])))
            elif op == "C": out.append(("C", float(c[1]), float(c[2]), float(c[3]), float(c[4]), float(c[5]), float(c[6])))
            elif op == "Z": out.append(("Z",))
        elif isinstance(c, dict):
            t = str(c.get("type") or c.get("op") or "").upper()
            pts = c.get("pts") or c.get("args") or c.get("points") or c.get("values") or []
            if t in ("M", "MOVETO") and pts: out.append(("M", float(pts[0][0]), float(pts[0][1])))
            elif t in ("L", "LINETO") and pts: out.append(("L", float(pts[0][0]), float(pts[0][1])))
            elif t in ("Q", "QCURVETO", "QUADTO") and pts:
                if len(pts) == 1: out.append(("L", float(pts[0][0]), float(pts[0][1])))
                elif len(pts) == 2: out.append(("Q", float(pts[0][0]), float(pts[0][1]), float(pts[1][0]), float(pts[1][1])))
                else:
                    valid = [p for p in pts if p is not None]
                    for idx in range(len(valid) - 2):
                        mx = 0.5 * (float(valid[idx][0]) + float(valid[idx + 1][0]))
                        my = 0.5 * (float(valid[idx][1]) + float(valid[idx + 1][1]))
                        out.append(("Q", float(valid[idx][0]), float(valid[idx][1]), mx, my))
                    if len(valid) >= 2: out.append(("Q", float(valid[-2][0]), float(valid[-2][1]), float(valid[-1][0]), float(valid[-1][1])))
            elif t in ("C", "CURVETO", "CUBICTO") and len(pts) >= 3:
                out.append(("C", float(pts[0][0]), float(pts[0][1]), float(pts[1][0]), float(pts[1][1]), float(pts[2][0]), float(pts[2][1])))
            elif t in ("Z", "CLOSEPATH", "CLOSE"): out.append(("Z",))
    return out

def translate_cmds(cmds, dx, dy):
    out = []
    for c in cmds:
        op = c[0]
        if op in ("M", "L"): out.append((op, c[1] + dx, c[2] + dy))
        elif op == "Q": out.append(("Q", c[1] + dx, c[2] + dy, c[3] + dx, c[4] + dy))
        elif op == "C": out.append(("C", c[1] + dx, c[2] + dy, c[3] + dx, c[4] + dy, c[5] + dx, c[6] + dy))
        elif op == "Z": out.append(("Z",))
    return out

# =============================================================================
# 3. MÉTRIQUES GÉOMÉTRIQUES VECTORIELLES (CHAMFER, HD95) & IOU/SSIM 192x192
# =============================================================================
def estimate_arc_length(cmds):
    tot, cx, cy, sx, sy = 0.0, 0.0, 0.0, 0.0, 0.0
    for c in cmds:
        op = c[0]
        if op == "M": cx, cy = c[1], c[2]; sx, sy = cx, cy
        elif op == "L": tot += np.hypot(c[1]-cx, c[2]-cy); cx, cy = c[1], c[2]
        elif op == "Q":
            tot += 0.5 * (np.hypot(c[3]-cx, c[4]-cy) + np.hypot(c[1]-cx, c[2]-cy) + np.hypot(c[3]-c[1], c[4]-c[2]))
            cx, cy = c[3], c[4]
        elif op == "C":
            tot += np.hypot(c[5]-cx, c[6]-cy) * 1.15; cx, cy = c[5], c[6]
        elif op == "Z": tot += np.hypot(sx-cx, sy-cy); cx, cy = sx, sy
    return tot

def sample_uniform_boundary(cmds, max_pts=300):
    """Échantillonne uniformément le contour pour le calcul de distance Chamfer / Hausdorff."""
    tot_len = estimate_arc_length(cmds)
    step = max(14.0, tot_len / float(max_pts))
    pts = []
    cx, cy, sx, sy = 0.0, 0.0, 0.0, 0.0
    for c in cmds:
        op = c[0]
        if op == "M":
            cx, cy = c[1], c[2]; sx, sy = cx, cy
            pts.append((cx, cy))
        elif op == "L":
            tx, ty = c[1], c[2]
            d = np.hypot(tx - cx, ty - cy)
            n = max(1, int(np.ceil(d / step)))
            for i in range(1, n + 1):
                f = i / n
                pts.append((cx + (tx - cx) * f, cy + (ty - cy) * f))
            cx, cy = tx, ty
        elif op == "Q":
            p1x, p1y, p2x, p2y = c[1], c[2], c[3], c[4]
            est = 0.5 * (np.hypot(p2x-cx, p2y-cy) + np.hypot(p1x-cx, p1y-cy) + np.hypot(p2x-p1x, p2y-p1y))
            n = max(2, int(np.ceil(est / step)))
            for i in range(1, n + 1):
                t = i / n; omt = 1.0 - t
                pts.append((omt*omt*cx + 2*omt*t*p1x + t*t*p2x, omt*omt*cy + 2*omt*t*p1y + t*t*p2y))
            cx, cy = p2x, p2y
        elif op == "C":
            p1x, p1y, p2x, p2y, p3x, p3y = c[1], c[2], c[3], c[4], c[5], c[6]
            est = np.hypot(p3x-cx, p3y-cy) * 1.15
            n = max(3, int(np.ceil(est / step)))
            for i in range(1, n + 1):
                t = i / n; omt = 1.0 - t
                pts.append((omt**3*cx + 3*omt*omt*t*p1x + 3*omt*t*t*p2x + t**3*p3x,
                            omt**3*cy + 3*omt*omt*t*p1y + 3*omt*t*t*p2y + t**3*p3y))
            cx, cy = p3x, p3y
        elif op == "Z":
            d = np.hypot(sx - cx, sy - cy)
            if d > 1.0:
                n = max(1, int(np.ceil(d / step)))
                for i in range(1, n + 1):
                    f = i / n
                    pts.append((cx + (sx - cx) * f, cy + (sy - cy) * f))
            cx, cy = sx, sy
    return np.array(pts, dtype=np.float32) if pts else np.zeros((0, 2), dtype=np.float32)

def compute_chamfer_hd95(pts_a, pts_b, align_centroid=False):
    if len(pts_a) == 0 or len(pts_b) == 0:
        return 0.0, 0.0, 0.0
    if align_centroid:
        pa = pts_a - np.mean(pts_a, axis=0, keepdims=True)
        pb = pts_b - np.mean(pts_b, axis=0, keepdims=True)
    else:
        pa, pb = pts_a, pts_b

    diff = pa[:, None, :] - pb[None, :, :]
    d2 = np.sum(diff * diff, axis=2)
    d_fwd = np.sqrt(np.min(d2, axis=1))
    d_bwd = np.sqrt(np.min(d2, axis=0))

    chamfer = 0.5 * (float(np.mean(d_fwd)) + float(np.mean(d_bwd)))
    hd95 = max(float(np.percentile(d_fwd, 95)), float(np.percentile(d_bwd, 95)))
    hd_max = max(float(np.max(d_fwd)), float(np.max(d_bwd)))
    return chamfer, hd95, hd_max

def signed_area(pts):
    if len(pts) < 3: return 0.0
    x, y = pts[:, 0], pts[:, 1]
    return 0.5 * float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))

def sample_subpath_dense_poly(sub, step=10.0):
    pts = []
    cx, cy, sx, sy = 0.0, 0.0, 0.0, 0.0
    for c in sub:
        op = c[0]
        if op == "M": cx, cy = c[1], c[2]; sx, sy = cx, cy; pts.append((cx, cy))
        elif op == "L": pts.append((c[1], c[2])); cx, cy = c[1], c[2]
        elif op == "Q":
            p1x, p1y, p2x, p2y = c[1], c[2], c[3], c[4]
            est = abs(p2x-cx)+abs(p2y-cy)+abs(p1x-cx)+abs(p1y-cy)
            steps = max(2, min(14, int(est/step)))
            for i in range(1, steps+1):
                t = i/steps; omt = 1.0-t
                pts.append((omt*omt*cx+2*omt*t*p1x+t*t*p2x, omt*omt*cy+2*omt*t*p1y+t*t*p2y))
            cx, cy = p2x, p2y
        elif op == "C":
            p1x, p1y, p2x, p2y, p3x, p3y = c[1], c[2], c[3], c[4], c[5], c[6]
            est = abs(p3x-cx)+abs(p3y-cy)+abs(p1x-cx)+abs(p1y-cy)
            steps = max(3, min(16, int(est/step)))
            for i in range(1, steps+1):
                t = i/steps; omt = 1.0-t
                pts.append((omt**3*cx+3*omt*omt*t*p1x+3*omt*t*t*p2x+t**3*p3x, omt**3*cy+3*omt*omt*t*p1y+3*omt*t*t*p2y+t**3*p3y))
            cx, cy = p3x, p3y
        elif op == "Z":
            if abs(cx-sx)>0.5 or abs(cy-sy)>0.5: pts.append((sx, sy))
            cx, cy = sx, sy
    return np.array(pts, dtype=np.float32) if pts else np.zeros((0, 2), dtype=np.float32)

def rasterize_glyph_192(cmds, origin_x, top_y, scale, size=192):
    subs = split_subpaths(cmds)
    polys = []
    for sub in subs:
        pts = sample_subpath_dense_poly(sub, step=10.0)
        if len(pts) >= 3:
            ar = signed_area(pts)
            if abs(ar) > 0.5: polys.append((abs(ar), ar, pts))
    if not polys:
        return np.zeros((size, size), dtype=bool)
    polys.sort(key=lambda it: it[0], reverse=True)
    ink_sign = 1.0 if polys[0][1] >= 0 else -1.0
    master = np.zeros((size, size), dtype=bool)
    for _, ar, pts in polys:
        img = Image.new("1", (size, size), 0)
        draw = ImageDraw.Draw(img)
        sx = (pts[:, 0] - origin_x) * scale
        sy = (top_y - pts[:, 1]) * scale
        draw.polygon(list(zip(sx.tolist(), sy.tolist())), fill=1)
        sub_m = np.array(img, dtype=bool)
        if ar * ink_sign >= 0: master |= sub_m
        else: master &= ~sub_m
    return master

_GK = np.exp(-((np.arange(11, dtype=np.float32) - 5.0) ** 2) / (2.0 * 1.5 ** 2))
_GK /= _GK.sum()

def compute_ssim_fast(mask_a, mask_b):
    img_a = np.where(mask_a, 0.0, 255.0).astype(np.float32)
    img_b = np.where(mask_b, 0.0, 255.0).astype(np.float32)
    def blur(arr):
        h, w = arr.shape
        t = np.zeros((h, w - 10), dtype=np.float32)
        for k in range(11): t += _GK[k] * arr[:, k : w - 10 + k]
        o = np.zeros((h - 10, w - 10), dtype=np.float32)
        for k in range(11): o += _GK[k] * t[k : h - 10 + k, :]
        return o
    C1, C2 = (0.01 * 255.0) ** 2, (0.03 * 255.0) ** 2
    mu1, mu2 = blur(img_a), blur(img_b)
    mu1_sq, mu2_sq, mu1_mu2 = mu1*mu1, mu2*mu2, mu1*mu2
    s1 = blur(img_a*img_a) - mu1_sq
    s2 = blur(img_b*img_b) - mu2_sq
    s12 = blur(img_a*img_b) - mu1_mu2
    return float(np.mean(((2*mu1_mu2 + C1)*(2*s12 + C2)) / np.maximum((mu1_sq+mu2_sq+C1)*(s1+s2+C2), 1e-8)))

def best_aligned_iou(mask_a, mask_b):
    """Calcule IoU exact et meilleur IoU dans un micro-voisinage ±2 px (compense le jitter de bordure)."""
    sa, sb = int(np.sum(mask_a)), int(np.sum(mask_b))
    if sa == 0 and sb == 0: return 1.0, 1.0
    if sa == 0 or sb == 0: return 0.0, 0.0
    inter0 = int(np.sum(mask_a & mask_b))
    iou0 = inter0 / float(sa + sb - inter0)
    best_iou = iou0
    h, w = mask_a.shape
    for dy in (-2, -1, 0, 1, 2):
        y0a, y1a = max(0, dy), min(h, h + dy)
        y0b, y1b = max(0, -dy), min(h, h - dy)
        for dx in (-2, -1, 0, 1, 2):
            if dx == 0 and dy == 0: continue
            x0a, x1a = max(0, dx), min(w, w + dx)
            x0b, x1b = max(0, -dx), min(w, w - dx)
            inter = int(np.sum(mask_a[y0a:y1a, x0a:x1a] & mask_b[y0b:y1b, x0b:x1b]))
            iou = inter / float(sa + sb - inter)
            if iou > best_iou:
                best_iou = iou
    return iou0, best_iou

# =============================================================================
# 4. WORKERS TRACK A (RDO PUR) & TRACK B (END-TO-END)
# =============================================================================
_cur_opt = None
_cur_raw = None

def init_worker_a(opt_db_path):
    global _cur_opt
    _cur_opt = sqlite3.connect(f"file:{opt_db_path}?mode=ro", uri=True).cursor()

def eval_batch_track_a(batch):
    """Compare qcf_optimized.db (0% vierge) vs .qvec (11% RDO) sur les mêmes archétypes."""
    global _cur_opt
    ids = [b[0] for b in batch]
    ph = ",".join("?" for _ in ids)
    _cur_opt.execute(f"SELECT archetype_id, text_content, optimized_path_commands FROM archetype_glyphs WHERE archetype_id IN ({ph});", ids)
    opt_map = {r[0]: (r[1], r[2]) for r in _cur_opt.fetchall()}

    chamfers, hd95s, hds_max, ious_192, ssims_192 = [], [], [], [], []
    for db_id, qvec_cmds in batch:
        if db_id not in opt_map: continue
        txt, pj = opt_map[db_id]
        raw0_cmds = strip_waqf_from_pristine(db_id, txt, normalize_json_cmds(pj))
        if not raw0_cmds or not qvec_cmds: continue

        pts0 = sample_uniform_boundary(raw0_cmds, max_pts=300)
        ptsq = sample_uniform_boundary(qvec_cmds, max_pts=300)
        ch, h95, hmax = compute_chamfer_hd95(pts0, ptsq, align_centroid=False)
        chamfers.append(ch); hd95s.append(h95); hds_max.append(hmax)

        x1, y1, x2, y2 = get_bbox(raw0_cmds)
        cx, cy = (x1 + x2) * 0.5, (y1 + y2) * 0.5
        sc = 168.0 / max(x2 - x1, y2 - y1, 20.0)
        ox, ty = cx - 96.0 / sc, cy + 96.0 / sc
        m0 = rasterize_glyph_192(raw0_cmds, ox, ty, sc, size=192)
        mq = rasterize_glyph_192(qvec_cmds, ox, ty, sc, size=192)
        iou0, _ = best_aligned_iou(m0, mq)
        ious_192.append(iou0)
        ssims_192.append(compute_ssim_fast(m0, mq))

    return chamfers, hd95s, hds_max, ious_192, ssims_192

def init_worker_b(raw_db_path):
    global _cur_raw
    _cur_raw = sqlite3.connect(f"file:{raw_db_path}?mode=ro", uri=True).cursor()

def eval_page_track_b(task):
    """Compare QCF V4 brut vs .qvec (avec Waqfs) sur toutes les occurrences d'une page."""
    page_num, items = task
    global _cur_raw
    uids = list({it['raw_uid'] for it in items if it['raw_uid']})
    raw_cache = {}
    if uids:
        ph = ",".join("?" for _ in uids)
        _cur_raw.execute(f"SELECT glyph_uid, path_commands FROM raw_glyphs WHERE glyph_uid IN ({ph});", uids)
        for u, pj in _cur_raw.fetchall():
            raw_cache[u] = normalize_json_cmds(pj)

    ch_all, h95_all, iou0_all, iou_al_all = [], [], [], []
    ch_std, ch_waqf, ch_ros = [], [], []
    iou_std, iou_waqf, iou_ros = [], [], []

    for it in items:
        rcmds = raw_cache.get(it['raw_uid'])
        qcmds = it['qvec_cmds']
        if not rcmds or not qcmds: continue

        pr = sample_uniform_boundary(rcmds, max_pts=260)
        pq = sample_uniform_boundary(qcmds, max_pts=260)
        if len(pr) == 0 or len(pq) == 0: continue

        # Alignement par centroïde réel du contour (sans biais de boîte englobante)
        ch, h95, _ = compute_chamfer_hd95(pr, pq, align_centroid=True)
        ch_all.append(ch); h95_all.append(h95)

        rx1, ry1, rx2, ry2 = get_bbox(rcmds)
        qx1, qy1, qx2, qy2 = get_bbox(qcmds)
        sc = 160.0 / max(rx2 - rx1, ry2 - ry1, qx2 - qx1, qy2 - qy1, 20.0)
        mr_c = np.mean(pr, axis=0)
        mq_c = np.mean(pq, axis=0)
        mr = rasterize_glyph_192(rcmds, float(mr_c[0]) - 96.0 / sc, float(mr_c[1]) + 96.0 / sc, sc, size=192)
        mq = rasterize_glyph_192(qcmds, float(mq_c[0]) - 96.0 / sc, float(mq_c[1]) + 96.0 / sc, sc, size=192)
        i0, ial = best_aligned_iou(mr, mq)
        iou0_all.append(i0); iou_al_all.append(ial)

        if it['waqf_code'] > 0:
            ch_waqf.append(ch); iou_waqf.append(ial)
        elif it['wtype'] == 'end':
            ch_ros.append(ch); iou_ros.append(ial)
        elif it['wtype'] == 'word':
            ch_std.append(ch); iou_std.append(ial)

    return ch_all, h95_all, iou0_all, iou_al_all, ch_std, ch_waqf, ch_ros, iou_std, iou_waqf, iou_ros

# =============================================================================
# 5. MAIN
# =============================================================================
def main():
    parser = argparse.ArgumentParser(description="Ablation géométrique complète (Chamfer, HD95, IoU 192x192)")
    parser.add_argument("--raw-db", type=str, default=find_file("qcf_raw_extracted.db"))
    parser.add_argument("--opt-db", type=str, default=find_file("qcf_optimized.db"))
    parser.add_argument("--db-3l", type=str, default=find_file("qcf_tol_3levels.db"))
    parser.add_argument("--qvec", type=str, default=find_file("qcf4_lite.qvec"))
    parser.add_argument("--workers", type=int, default=0)
    args = parser.parse_args()

    for lbl, p in [("qcf_raw_extracted.db", args.raw_db), ("qcf_optimized.db", args.opt_db), ("qcf_tol_3levels.db", args.db_3l), ("qcf4_lite.qvec", args.qvec)]:
        if not os.path.exists(p):
            print(f"❌ Fichier manquant : {lbl} ({p})")
            return

    num_workers = args.workers if args.workers > 0 else max(1, (os.cpu_count() or 4) - 1)
    # Facteurs de conversion UPM (2048) -> pixels écran mobile réels
    PX_STAGE_600 = 38.5 / 2048.0   # Stage interne Tarsikh 600x945 (fontSize ~38.5px)
    PX_MOBILE_1080 = 64.0 / 2048.0 # Affichage mobile haute densité (~1080px de large)

    print("=" * 94)
    print(" 📐 AUDIT GÉOMÉTRIQUE & ÉTUDE D'ABLATION (CHAMFER, HD95, IOU HAUTE RÉSOLUTION)")
    print("=" * 94)
    t0 = time.time()

    archetypes, waqf_glyphs, qvec_pages = load_qvec(args.qvec)
    conn3 = sqlite3.connect(f"file:{args.db_3l}?mode=ro", uri=True)
    db_ids = [r[0] for r in conn3.execute("SELECT archetype_id FROM archetype_glyphs ORDER BY archetype_id ASC;").fetchall()]
    opt_types = {}
    for p, l, pos, wt in conn3.execute("SELECT page_number, line_number, word_position, word_type FROM mushaf_layout_optimized;").fetchall():
        opt_types.setdefault(p, {})[(l, pos)] = wt
    conn3.close()

    # -------------------------------------------------------------------------
    # TRACK A : ERREUR PURE DU RDO 11% (25 707 ARCHÉTYPES SANS CLUSTERING)
    # -------------------------------------------------------------------------
    print(f"\n-> [Track A] Évaluation pure RDO 11% sur {len(archetypes):,} archétypes ({num_workers} cœurs)...")
    t_a = time.time()
    batches_a = []
    batch_sz = 200
    pairs_a = list(zip(db_ids, archetypes))
    for i in range(0, len(pairs_a), batch_sz):
        batches_a.append(pairs_a[i : i + batch_sz])

    a_ch, a_h95, a_hmax, a_iou, a_ssim = [], [], [], [], []
    with multiprocessing.Pool(processes=num_workers, initializer=init_worker_a, initargs=(args.opt_db,)) as pool:
        for idx, res in enumerate(pool.imap_unordered(eval_batch_track_a, batches_a)):
            c, h95, hm, io, ss = res
            a_ch.extend(c); a_h95.extend(h95); a_hmax.extend(hm); a_iou.extend(io); a_ssim.extend(ss)
            print(f"   Track A : {min(len(pairs_a), (idx+1)*batch_sz):,}/{len(pairs_a):,}", end="\r", flush=True)

    a_ch, a_h95, a_hmax = np.array(a_ch), np.array(a_h95), np.array(a_hmax)
    a_iou, a_ssim = np.array(a_iou), np.array(a_ssim)
    print(f"   ✔ Track A terminé en {time.time()-t_a:.1f}s ({len(a_ch):,} archétypes mesurés).")

    # -------------------------------------------------------------------------
    # TRACK B : END-TO-END (QCF V4 BRUT vs .QVEC SUR LES 84 109 MOTS)
    # -------------------------------------------------------------------------
    print(f"\n-> [Track B] Évaluation End-to-End sur 604 pages / 84 109 mots ({num_workers} cœurs)...")
    t_b = time.time()
    conn_r = sqlite3.connect(f"file:{args.raw_db}?mode=ro", uri=True)
    raw_by_page = {}
    for p, l, pos, uid in conn_r.execute("SELECT page_number, line_number, word_position, glyph_uid FROM mushaf_layout;").fetchall():
        raw_by_page.setdefault(p, {})[(l, pos)] = uid
    conn_r.close()

    tasks_b = []
    for p in range(1, 605):
        prm = raw_by_page.get(p, {})
        ptm = opt_types.get(p, {})
        items = []
        for lno, pos, arch_id, wc, ax, ay in qvec_pages[p]:
            cmds = list(archetypes[arch_id])
            if wc > 0 and wc in waqf_glyphs:
                cmds.extend(translate_cmds(waqf_glyphs[wc], ax, ay))
            items.append({'raw_uid': prm.get((lno, pos)), 'wtype': ptm.get((lno, pos), 'word'), 'waqf_code': wc, 'qvec_cmds': cmds})
        tasks_b.append((p, items))

    b_ch, b_h95, b_iou0, b_ioual = [], [], [], []
    b_ch_std, b_ch_waqf, b_ch_ros = [], [], []
    b_iou_std, b_iou_waqf, b_iou_ros = [], [], []

    with multiprocessing.Pool(processes=num_workers, initializer=init_worker_b, initargs=(args.raw_db,)) as pool:
        for idx, res in enumerate(pool.imap_unordered(eval_page_track_b, tasks_b, chunksize=2)):
            ch, h95, i0, ial, cs, cw, cr, istd, iwaq, iros = res
            b_ch.extend(ch); b_h95.extend(h95); b_iou0.extend(i0); b_ioual.extend(ial)
            b_ch_std.extend(cs); b_ch_waqf.extend(cw); b_ch_ros.extend(cr)
            b_iou_std.extend(istd); b_iou_waqf.extend(iwaq); b_iou_ros.extend(iros)
            if (idx + 1) % 20 == 0 or (idx + 1) == 604:
                print(f"   Track B : {idx+1:3d}/604 pages | Chamfer moy: {np.mean(b_ch):.1f} UPM ({np.mean(b_ch)*PX_STAGE_600:.2f} px)", end="\r", flush=True)

    b_ch, b_h95 = np.array(b_ch), np.array(b_h95)
    b_iou0, b_ioual = np.array(b_iou0), np.array(b_ioual)
    print(f"\n   ✔ Track B terminé en {time.time()-t_b:.1f}s ({len(b_ch):,} mots mesurés).")

    # -------------------------------------------------------------------------
    # RAPPORT FINAL PUBLIABLE
    # -------------------------------------------------------------------------
    print("\n" + "=" * 94)
    print(" 🏆 SYNTHÈSE GÉOMÉTRIQUE POUR ARTICLE SCIENTIFIQUE")
    print("=" * 94)
    print(" [TRACK A] IMPACT PUR DU RDO 11% + VARINT (25 707 archétypes — 0% pré-RDO vs .qvec)")
    print(f"   • Distance Chamfer Symétrique Moyenne : {np.mean(a_ch):5.1f} UPM  ({np.mean(a_ch)*PX_STAGE_600:.2f} px @600w | {np.mean(a_ch)*PX_MOBILE_1080:.2f} px @1080w)")
    print(f"   • Distance Chamfer Médiane            : {np.median(a_ch):5.1f} UPM  ({np.median(a_ch)*PX_STAGE_600:.2f} px @600w)")
    print(f"   • Distance Hausdorff 95% (HD95) Moy.  : {np.mean(a_h95):5.1f} UPM  ({np.mean(a_h95)*PX_STAGE_600:.2f} px @600w | {np.mean(a_h95)*PX_MOBILE_1080:.2f} px @1080w)")
    print(f"   • IoU Exact Haute Résolution (192x192): {np.mean(a_iou)*100:.2f}% (Médiane: {np.median(a_iou)*100:.2f}%)")
    print(f"   • SSIM Moyen sur Archétype (192x192)  : {np.mean(a_ssim):.4f} (Médiane: {np.median(a_ssim):.4f})")
    print("─" * 94)
    print(" [TRACK B] PIPELINE COMPLET END-TO-END (QCF V4 brut vs .qvec sur 84 109 occurrences)")
    print(f"   • Distance Chamfer Moyenne (Centroïde): {np.mean(b_ch):5.1f} UPM  ({np.mean(b_ch)*PX_STAGE_600:.2f} px @600w | {np.mean(b_ch)*PX_MOBILE_1080:.2f} px @1080w)")
    print(f"   • Distance Chamfer Médiane            : {np.median(b_ch):5.1f} UPM  ({np.median(b_ch)*PX_STAGE_600:.2f} px @600w)")
    print(f"   • Distance Hausdorff 95% (HD95) Moy.  : {np.mean(b_h95):5.1f} UPM  ({np.mean(b_h95)*PX_STAGE_600:.2f} px @600w)")
    print(f"   • IoU 192x192 (Centroïde pur)         : {np.mean(b_iou0)*100:.2f}%")
    print(f"   • IoU 192x192 (Recalage optimal ±2px) : {np.mean(b_ioual)*100:.2f}% (Médiane: {np.median(b_ioual)*100:.2f}%)")
    if b_ch_std:
        print(f"     ├─ Mots standards ({len(b_ch_std):,})  : Chamfer {np.mean(b_ch_std):4.1f} UPM ({np.mean(b_ch_std)*PX_STAGE_600:.2f} px) | IoU recalé {np.mean(b_iou_std)*100:.2f}%")
    if b_ch_waqf:
        print(f"     ├─ Mots avec Waqf ({len(b_ch_waqf):,})   : Chamfer {np.mean(b_ch_waqf):4.1f} UPM ({np.mean(b_ch_waqf)*PX_STAGE_600:.2f} px) | IoU recalé {np.mean(b_iou_waqf)*100:.2f}%")
    if b_ch_ros:
        print(f"     └─ Rosaces versets ({len(b_ch_ros):,}) : Chamfer {np.mean(b_ch_ros):4.1f} UPM ({np.mean(b_ch_ros)*PX_STAGE_600:.2f} px) | IoU recalé {np.mean(b_iou_ros)*100:.2f}%")
    print("=" * 94)

    summary_txt = os.path.join(SCRIPT_DIR, "audit_geometric_ablation_summary.txt")
    with open(summary_txt, "w", encoding="utf-8") as f:
        f.write(f"Track A (25707 arch): Chamfer={np.mean(a_ch):.2f} UPM ({np.mean(a_ch)*PX_STAGE_600:.3f}px), HD95={np.mean(a_h95):.2f} UPM, IoU192={np.mean(a_iou)*100:.2f}%, SSIM192={np.mean(a_ssim):.4f}\n")
        f.write(f"Track B (84109 mots): Chamfer={np.mean(b_ch):.2f} UPM ({np.mean(b_ch)*PX_STAGE_600:.3f}px), HD95={np.mean(b_h95):.2f} UPM, IoU_aligned={np.mean(b_ioual)*100:.2f}%\n")
    print(f"✔ Résumé sauvegardé dans : {os.path.basename(summary_txt)} (Temps total: {time.time()-t0:.1f}s)")

if __name__ == "__main__":
    main()