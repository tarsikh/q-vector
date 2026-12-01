"""
audit_604_pages_ssim_iou.py - Audit Quantitatif Exhaustif (604 pages / ~84 109 mots)
Compare : Original QCF V4 brut (qcf_raw_extracted.db) vs Binaire compilé (qcf4_lite.qvec v6).
Projet Q-Vector.

- Zéro dépendance lourde : utilise uniquement NumPy, Pillow, SQLite et stdlib Python 3.14+ (compression.zstd).
- Faible empreinte RAM (< 300 Mo total sur 7 workers).
- Calcule : Word Shape IoU/SSIM (avec Waqfs ré-ancrés), Full-Page SSIM (Wang 2004), Exact IoU et IoU ±1px / ±2px.
- Exporte : audit_604_results.csv + audit_604_summary.html (inspection des pires/meilleures pages).
"""

import os
import sys
import csv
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
    try:
        import zstandard as ext_zstd
        def zstd_decompress(data):
            return ext_zstd.ZstdDecompressor().decompress(data)
    except ImportError:
        print("❌ Erreur : Aucun décodeur Zstandard trouvé (requiert Python 3.14+ ou `pip install zstandard`).")
        sys.exit(1)

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

def find_file(filename):
    candidates = [
        os.path.join(SCRIPT_DIR, "..", filename),
        os.path.join(SCRIPT_DIR, filename),
    ]
    for p in candidates:
        if os.path.exists(p):
            return os.path.abspath(p)
    return os.path.join(SCRIPT_DIR, "..", filename)

# =============================================================================
# 1. DÉCODEUR BINAIRE QVEC v6 (LECTURE DIRECTE DE qcf4_lite.qvec)
# =============================================================================
def decode_zigzag(n):
    return (n >> 1) ^ -(n & 1)

def decode_raw_stream(opcodes, coords):
    c_idx = 0
    c_len = len(coords)
    lx, ly = 0, 0
    last_op = -1
    cmds = []

    def read_varint():
        nonlocal c_idx
        res, shift = 0, 0
        while c_idx < c_len:
            b = coords[c_idx]
            c_idx += 1
            res |= (b & 0x7F) << shift
            if not (b & 0x80):
                break
            shift += 7
        return res

    for byte in opcodes:
        for shift in (6, 4, 2, 0):
            op = (byte >> shift) & 0x03
            if op == 1:
                lx += decode_zigzag(read_varint())
                ly += decode_zigzag(read_varint())
                cmds.append(("M", float(lx), float(ly)))
                last_op = 1
            elif op == 2:
                lx += decode_zigzag(read_varint())
                ly += decode_zigzag(read_varint())
                cmds.append(("L", float(lx), float(ly)))
                last_op = 2
            elif op == 3:
                cx = lx + decode_zigzag(read_varint())
                cy = ly + decode_zigzag(read_varint())
                lx = cx + decode_zigzag(read_varint())
                ly = cy + decode_zigzag(read_varint())
                cmds.append(("Q", float(cx), float(cy), float(lx), float(ly)))
                last_op = 3
            elif op == 0:
                if last_op in (1, 2, 3):
                    cmds.append(("Z",))
                    last_op = 0
    return cmds

def load_qvec_v6(qvec_path):
    with open(qvec_path, "rb") as f:
        data = f.read()

    if data[:4] != b"QVEC":
        raise ValueError("Fichier .qvec invalide (magic mismatch)")
    version, total_pages = struct.unpack_from("<HH", data, 4)
    if version not in (5, 6):
        raise ValueError(f"Version .qvec non supportée : {version}")

    if version == 6:
        total_arch, total_words, total_waqfs, max_mw_id = struct.unpack_from("<IIII", data, 8)
        upm, flags = struct.unpack_from("<HH", data, 24)
        p_idx_off, g_idx_off, wg_off, geom_off, lk_off, lay_off = struct.unpack_from("<IIIIII", data, 28)
        comp_geom_sz, uncomp_geom_sz, comp_lk_sz, uncomp_lk_sz = struct.unpack_from("<IIII", data, 52)
    else:
        total_arch, total_words, total_waqfs = struct.unpack_from("<III", data, 8)
        upm, flags = struct.unpack_from("<HH", data, 20)
        p_idx_off, g_idx_off, wg_off, geom_off, lay_off = struct.unpack_from("<IIIII", data, 24)
        comp_geom_sz, uncomp_geom_sz = struct.unpack_from("<II", data, 44)

    glyph_offsets = struct.unpack_from(f"<{total_arch}I", data, g_idx_off)

    # Décodage des 5 glyphes canoniques de Waqf
    waqf_glyphs = {}
    wc = wg_off
    for code in range(1, 6):
        op_len = struct.unpack_from("<H", data, wc)[0]; wc += 2
        opcodes = data[wc : wc + op_len]; wc += op_len
        cd_len = struct.unpack_from("<H", data, wc)[0]; wc += 2
        coords = data[wc : wc + cd_len]; wc += cd_len
        waqf_glyphs[code] = decode_raw_stream(opcodes, coords)

    # Décompression de la géométrie
    geom = zstd_decompress(data[geom_off : geom_off + comp_geom_sz])

    # Décodage des 25 707 archétypes en mémoire
    archetypes = []
    geom_len = len(geom)
    for i in range(total_arch):
        off = glyph_offsets[i]
        adv_w = struct.unpack_from("<h", geom, off)[0]
        op_len = struct.unpack_from("<H", geom, off + 2)[0]
        opcodes = geom[off + 4 : off + 4 + op_len]
        end_off = glyph_offsets[i + 1] if (i + 1 < total_arch) else geom_len
        coords = geom[off + 4 + op_len : end_off]
        cmds = decode_raw_stream(opcodes, coords)
        archetypes.append((float(adv_w if adv_w > 0 else 1200), cmds))

    # Extraction des 604 pages
    pages_layout = {}
    for p in range(1, total_pages + 1):
        f_off, w_cnt, l_cnt, _ = struct.unpack_from("<IHBB", data, p_idx_off + (p - 1) * 8)
        base = lay_off + f_off
        items = []
        for idx in range(w_cnt):
            arch_id, meta, ax, ay = struct.unpack_from("<HHhh", data, base + idx * 8)
            line_no = meta & 0x0F
            word_pos = (meta >> 4) & 0x3F
            waqf_code = (meta >> 10) & 0x07
            items.append((line_no, word_pos, arch_id, waqf_code, float(ax), float(ay)))
        pages_layout[p] = items

    return archetypes, waqf_glyphs, pages_layout

# =============================================================================
# 2. NORMALISATION COMMANDES BRUTES (PHASE 1) & GÉOMÉTRIE
# =============================================================================
def normalize_raw_cmds(raw_json):
    data = json.loads(raw_json)
    out = []
    for c in data:
        if isinstance(c, (list, tuple)):
            op = c[0]
            if op in ("M", "L"):
                out.append((op, float(c[1]), float(c[2])))
            elif op == "Q":
                out.append(("Q", float(c[1]), float(c[2]), float(c[3]), float(c[4])))
            elif op == "C":
                out.append(("C", float(c[1]), float(c[2]), float(c[3]), float(c[4]), float(c[5]), float(c[6])))
            elif op == "Z":
                out.append(("Z",))
        elif isinstance(c, dict):
            t = str(c.get("type") or c.get("op") or "").upper()
            pts = c.get("pts") or c.get("args") or c.get("points") or c.get("values") or []
            if t in ("M", "MOVETO") and pts:
                out.append(("M", float(pts[0][0]), float(pts[0][1])))
            elif t in ("L", "LINETO") and pts:
                out.append(("L", float(pts[0][0]), float(pts[0][1])))
            elif t in ("Q", "QCURVETO", "QUADTO") and pts:
                if len(pts) == 1:
                    out.append(("L", float(pts[0][0]), float(pts[0][1])))
                elif len(pts) == 2:
                    out.append(("Q", float(pts[0][0]), float(pts[0][1]), float(pts[1][0]), float(pts[1][1])))
                else:
                    # Spline quadratique multi-points TrueType (points médians implicites)
                    valid = [p for p in pts if p is not None]
                    for idx in range(len(valid) - 2):
                        mx = 0.5 * (float(valid[idx][0]) + float(valid[idx + 1][0]))
                        my = 0.5 * (float(valid[idx][1]) + float(valid[idx + 1][1]))
                        out.append(("Q", float(valid[idx][0]), float(valid[idx][1]), mx, my))
                    if len(valid) >= 2:
                        out.append(("Q", float(valid[-2][0]), float(valid[-2][1]), float(valid[-1][0]), float(valid[-1][1])))
            elif t in ("C", "CURVETO", "CUBICTO") and len(pts) >= 3:
                out.append(("C", float(pts[0][0]), float(pts[0][1]), float(pts[1][0]), float(pts[1][1]), float(pts[2][0]), float(pts[2][1])))
            elif t in ("Z", "CLOSEPATH", "CLOSE"):
                out.append(("Z",))
    return out

def translate_cmds(cmds, dx, dy):
    out = []
    for c in cmds:
        op = c[0]
        if op in ("M", "L"):
            out.append((op, c[1] + dx, c[2] + dy))
        elif op == "Q":
            out.append(("Q", c[1] + dx, c[2] + dy, c[3] + dx, c[4] + dy))
        elif op == "C":
            out.append(("C", c[1] + dx, c[2] + dy, c[3] + dx, c[4] + dy, c[5] + dx, c[6] + dy))
        elif op == "Z":
            out.append(("Z",))
    return out

def get_bbox(cmds):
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
        return 0.0, 0.0, 0.0, 0.0
    return min(xs), min(ys), max(xs), max(ys)

def sample_subpath_to_poly(sub, step=12.0):
    pts = []
    cx, cy = 0.0, 0.0
    sx, sy = 0.0, 0.0
    for c in sub:
        op = c[0]
        if op == "M":
            cx, cy = c[1], c[2]
            sx, sy = cx, cy
            pts.append((cx, cy))
        elif op == "L":
            tx, ty = c[1], c[2]
            pts.append((tx, ty))
            cx, cy = tx, ty
        elif op == "Q":
            p1x, p1y, p2x, p2y = c[1], c[2], c[3], c[4]
            est = abs(p2x - cx) + abs(p2y - cy) + abs(p1x - cx) + abs(p1y - cy)
            steps = max(2, min(16, int(est / step)))
            for i in range(1, steps + 1):
                t = i / steps
                omt = 1.0 - t
                pts.append((omt * omt * cx + 2.0 * omt * t * p1x + t * t * p2x,
                            omt * omt * cy + 2.0 * omt * t * p1y + t * t * p2y))
            cx, cy = p2x, p2y
        elif op == "C":
            p1x, p1y, p2x, p2y, p3x, p3y = c[1], c[2], c[3], c[4], c[5], c[6]
            est = abs(p3x - cx) + abs(p3y - cy) + abs(p1x - cx) + abs(p1y - cy)
            steps = max(3, min(20, int(est / step)))
            for i in range(1, steps + 1):
                t = i / steps
                omt = 1.0 - t
                pts.append((omt**3 * cx + 3*omt*omt*t * p1x + 3*omt*t*t * p2x + t**3 * p3x,
                            omt**3 * cy + 3*omt*omt*t * p1y + 3*omt*t*t * p2y + t**3 * p3y))
            cx, cy = p3x, p3y
        elif op == "Z":
            if abs(cx - sx) > 0.5 or abs(cy - sy) > 0.5:
                pts.append((sx, sy))
            cx, cy = sx, sy
    return pts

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

def signed_area(pts):
    n = len(pts)
    if n < 3:
        return 0.0
    a = 0.0
    px, py = pts[-1]
    for x, y in pts:
        a += (px * y - x * py)
        px, py = x, y
    return 0.5 * a

def rasterize_glyph_winding(cmds, origin_x, top_y, cw, ch, scale, step=12.0):
    """Rastérisation exacte avec gestion des contre-formes / trous par aire signée."""
    subs = split_subpaths(cmds)
    polys = []
    for sub in subs:
        pts = sample_subpath_to_poly(sub, step=step)
        if len(pts) >= 3:
            ar = signed_area(pts)
            if abs(ar) > 0.5:
                polys.append((abs(ar), ar, pts))
    if not polys:
        return np.zeros((ch, cw), dtype=bool)

    polys.sort(key=lambda item: item[0], reverse=True)
    ink_sign = 1.0 if polys[0][1] >= 0 else -1.0

    master = np.zeros((ch, cw), dtype=bool)
    for _, ar, pts in polys:
        img = Image.new("1", (cw, ch), 0)
        draw = ImageDraw.Draw(img)
        s_pts = [((x - origin_x) * scale, (top_y - y) * scale) for x, y in pts]
        draw.polygon(s_pts, fill=1)
        sub_m = np.array(img, dtype=bool)
        if ar * ink_sign >= 0:
            master |= sub_m
        else:
            master &= ~sub_m
    return master

# =============================================================================
# 3. MÉTRIQUES EXACTES : SSIM (WANG 2004), IOU EXACT, IOU TOLÉRANCE ±1PX / ±2PX
# =============================================================================
def _gauss_kernel_1d(win_size=11, sigma=1.5):
    coords = np.arange(win_size, dtype=np.float32) - (win_size - 1) / 2.0
    g = np.exp(-(coords ** 2) / (2.0 * sigma ** 2))
    return g / g.sum()

_GK = _gauss_kernel_1d(11, 1.5)

def _gauss_blur_valid(arr):
    h, w = arr.shape
    if h < 12 or w < 12:
        return arr
    tmp = np.zeros((h, w - 10), dtype=np.float32)
    for k in range(11):
        tmp += _GK[k] * arr[:, k : w - 10 + k]
    out = np.zeros((h - 10, w - 10), dtype=np.float32)
    for k in range(11):
        out += _GK[k] * tmp[k : h - 10 + k, :]
    return out

def compute_ssim(mask_a, mask_b):
    """Wang et al. (2004) SSIM exact sur image 0..255 (fond blanc 255, encre noire 0)."""
    img_a = np.where(mask_a, 0.0, 255.0).astype(np.float32)
    img_b = np.where(mask_b, 0.0, 255.0).astype(np.float32)
    C1 = (0.01 * 255.0) ** 2
    C2 = (0.03 * 255.0) ** 2

    mu1 = _gauss_blur_valid(img_a)
    mu2 = _gauss_blur_valid(img_b)
    mu1_sq = mu1 * mu1
    mu2_sq = mu2 * mu2
    mu1_mu2 = mu1 * mu2

    sigma1_sq = _gauss_blur_valid(img_a * img_a) - mu1_sq
    sigma2_sq = _gauss_blur_valid(img_b * img_b) - mu2_sq
    sigma12 = _gauss_blur_valid(img_a * img_b) - mu1_mu2

    num = (2.0 * mu1_mu2 + C1) * (2.0 * sigma12 + C2)
    den = (mu1_sq + mu2_sq + C1) * (sigma1_sq + sigma2_sq + C2)
    ssim_map = num / np.maximum(den, 1e-8)
    return float(np.mean(ssim_map))

def dilate_1px(m):
    p = np.pad(m, 1, mode="constant", constant_values=False)
    return (
        p[0:-2, 0:-2] | p[0:-2, 1:-1] | p[0:-2, 2:] |
        p[1:-1, 0:-2] | p[1:-1, 1:-1] | p[1:-1, 2:] |
        p[2:,   0:-2] | p[2:,   1:-1] | p[2:,   2:]
    )

def compute_iou_metrics(mask_a, mask_b):
    sa = int(np.sum(mask_a))
    sb = int(np.sum(mask_b))
    if sa == 0 and sb == 0:
        return 1.0, 1.0, 1.0
    if sa == 0 or sb == 0:
        return 0.0, 0.0, 0.0
    inter = int(np.sum(mask_a & mask_b))
    union = sa + sb - inter
    exact_iou = inter / float(union)

    da1 = dilate_1px(mask_a)
    db1 = dilate_1px(mask_b)
    tol1_score = (int(np.sum(mask_a & db1)) + int(np.sum(mask_b & da1))) / float(sa + sb)

    da2 = dilate_1px(da1)
    db2 = dilate_1px(db1)
    tol2_score = (int(np.sum(mask_a & db2)) + int(np.sum(mask_b & da2))) / float(sa + sb)

    return exact_iou, tol1_score, tol2_score

# =============================================================================
# 4. MISE EN PAGE PAGE COMPLÈTE (IDENTIQUE POUR RAW QCF4 ET QVEC)
# =============================================================================
def layout_page_items(items_with_cmds, col_w_override=None):
    """Calcule (x, baseline_y) en UPM pour chaque élément sur la page."""
    lines = {}
    for it in items_with_cmds:
        lines.setdefault(it['line'], []).append(it)

    is_unwan = (items_with_cmds[0]['page'] in (1, 2)) if items_with_cmds else False
    max_nat_w = 0.0
    for lno, wl in lines.items():
        wl.sort(key=lambda x: x['pos'])
        tot = sum(w['adv'] for w in wl)
        nat = tot + max(0, len(wl) - 1) * 450.0
        if nat > max_nat_w:
            max_nat_w = nat

    col_w = col_w_override if col_w_override else (21000.0 if is_unwan else max(max_nat_w, 24000.0))
    center_x = col_w / 2.0
    baseline = 6500.0 if is_unwan else 4500.0

    placed = []
    for lno in sorted(lines.keys()):
        wl = lines[lno]
        tot = sum(w['adv'] for w in wl)
        k = len(wl)
        nat = tot + max(0, k - 1) * 450.0
        should_center = is_unwan or k <= 3 or nat < 0.88 * col_w

        if should_center:
            gap = 450.0 if k > 1 else 0.0
            curr_x = center_x + (tot + max(0, k - 1) * gap) / 2.0
        else:
            rem = col_w - tot
            gap = rem / (k - 1) if (rem > 0 and k > 1) else 250.0
            curr_x = col_w

        for w in wl:
            curr_x -= w['adv']
            placed.append((curr_x, baseline, w['cmds']))
            curr_x -= gap

        baseline += 4600.0 if (should_center and k <= 3) else 3850.0

    total_h = baseline + 2500.0
    return placed, col_w, total_h

def render_full_page_mask(placed_items, col_w, total_h, target_w=800):
    pad_x = 1500.0
    full_upm_w = col_w + 2.0 * pad_x
    scale = target_w / full_upm_w
    target_h = max(100, int(np.ceil(total_h * scale)))

    page_mask = np.zeros((target_h, target_w), dtype=bool)
    origin_page_x = -pad_x

    for gx, gy_base, cmds in placed_items:
        if not cmds:
            continue
        x1, y1, x2, y2 = get_bbox(cmds)
        if x2 <= x1 or y2 <= y1:
            continue

        # Coordonnées boîte locale sur la page
        px_min = int(np.floor((gx + x1 - origin_page_x) * scale)) - 1
        px_max = int(np.ceil((gx + x2 - origin_page_x) * scale)) + 1
        py_min = int(np.floor((gy_base - y2) * scale)) - 1
        py_max = int(np.ceil((gy_base - y1) * scale)) + 1

        # Clipping sécurité
        cx0 = max(0, px_min); cx1 = min(target_w, px_max)
        cy0 = max(0, py_min); cy1 = min(target_h, py_max)
        if cx1 <= cx0 or cy1 <= cy0:
            continue

        loc_w = cx1 - cx0
        loc_h = cy1 - cy0
        loc_orig_x = (cx0 / scale + origin_page_x) - gx
        loc_top_y = gy_base - (cy0 / scale)

        word_m = rasterize_glyph_winding(cmds, loc_orig_x, loc_top_y, loc_w, loc_h, scale, step=16.0)
        page_mask[cy0:cy1, cx0:cx1] |= word_m

    return page_mask

# =============================================================================
# 5. WORKER MULTIPROCESS (FAIBLE RAM, LECTURE SEULE SQLITE)
# =============================================================================
_worker_raw_cur = None

def init_worker(raw_db_path):
    global _worker_raw_cur
    # Ouverture en lecture seule URI pour zéro verrou SQLite
    conn = sqlite3.connect(f"file:{raw_db_path}?mode=ro", uri=True)
    _worker_raw_cur = conn.cursor()

def evaluate_single_page(task):
    """
    Évalue une page complète :
      1. IoU & SSIM mot-à-mot (forme alignée + origine exacte) sur tous les mots.
      2. SSIM, IoU exact, IoU ±1px et IoU ±2px sur la page entière (800px de large).
    """
    page_num, page_items = task
    global _worker_raw_cur

    # Extraction des glyphes bruts QCF V4 pour cette page uniquement (par Primary Key)
    uids = list({it['raw_uid'] for it in page_items if it['raw_uid']})
    raw_cache = {}
    if uids:
        placeholders = ",".join("?" for _ in uids)
        _worker_raw_cur.execute(
            f"SELECT glyph_uid, advance_width, path_commands FROM raw_glyphs WHERE glyph_uid IN ({placeholders});",
            uids
        )
        for uid, adv, pj in _worker_raw_cur.fetchall():
            raw_cache[uid] = (float(adv if adv and adv > 0 else 1200), normalize_raw_cmds(pj))

    raw_layout_items = []
    qvec_layout_items = []

    word_ious_aligned = []
    word_ious_tol1 = []
    word_ssims = []
    waqf_ious = []
    rosette_ious = []
    std_ious = []

    for it in page_items:
        raw_adv, raw_cmds = raw_cache.get(it['raw_uid'], (it['qvec_adv'], []))
        qvec_cmds = it['qvec_cmds']
        qvec_adv = it['qvec_adv']

        raw_layout_items.append({'page': page_num, 'line': it['line'], 'pos': it['pos'], 'adv': raw_adv, 'cmds': raw_cmds})
        qvec_layout_items.append({'page': page_num, 'line': it['line'], 'pos': it['pos'], 'adv': qvec_adv, 'cmds': qvec_cmds})

        # Évaluation Mot-à-Mot (Forme centrée sur boîte englobante, échelle ~96px)
        if raw_cmds and qvec_cmds:
            rx1, ry1, rx2, ry2 = get_bbox(raw_cmds)
            qx1, qy1, qx2, qy2 = get_bbox(qvec_cmds)
            rw, rh = max(rx2 - rx1, 20.0), max(ry2 - ry1, 20.0)
            qw, qh = max(qx2 - qx1, 20.0), max(qy2 - qy1, 20.0)

            max_dim = max(rw, rh, qw, qh)
            w_scale = 88.0 / max_dim
            cw, ch = 104, 104

            rcx, rcy = (rx1 + rx2) * 0.5, (ry1 + ry2) * 0.5
            qcx, qcy = (qx1 + qx2) * 0.5, (qy1 + qy2) * 0.5

            m_raw = rasterize_glyph_winding(raw_cmds, rcx - (cw / 2.0) / w_scale, rcy + (ch / 2.0) / w_scale, cw, ch, w_scale, step=12.0)
            m_qvec = rasterize_glyph_winding(qvec_cmds, qcx - (cw / 2.0) / w_scale, qcy + (ch / 2.0) / w_scale, cw, ch, w_scale, step=12.0)

            w_iou, w_tol1, _ = compute_iou_metrics(m_raw, m_qvec)
            w_ssim = compute_ssim(m_raw, m_qvec)

            word_ious_aligned.append(w_iou)
            word_ious_tol1.append(w_tol1)
            word_ssims.append(w_ssim)

            if it['waqf_code'] > 0:
                waqf_ious.append(w_iou)
            elif it['wtype'] == 'end':
                rosette_ious.append(w_iou)
            elif it['wtype'] == 'word':
                std_ious.append(w_iou)

    # Évaluation Pleine Page (Largeur 800px)
    placed_raw, col_w_raw, total_h_raw = layout_page_items(raw_layout_items)
    placed_qvec, _, total_h_qvec = layout_page_items(qvec_layout_items, col_w_override=col_w_raw)
    final_h = max(total_h_raw, total_h_qvec)

    page_m_raw = render_full_page_mask(placed_raw, col_w_raw, final_h, target_w=800)
    page_m_qvec = render_full_page_mask(placed_qvec, col_w_raw, final_h, target_w=800)

    # Harmonisation des dimensions si micro-écart
    ph = min(page_m_raw.shape[0], page_m_qvec.shape[0])
    page_m_raw = page_m_raw[:ph, :]
    page_m_qvec = page_m_qvec[:ph, :]

    p_iou, p_tol1, p_tol2 = compute_iou_metrics(page_m_raw, page_m_qvec)
    p_ssim = compute_ssim(page_m_raw, page_m_qvec)

    return {
        'page': page_num,
        'word_count': len(page_items),
        'page_ssim': p_ssim,
        'page_iou': p_iou,
        'page_tol1': p_tol1,
        'page_tol2': p_tol2,
        'word_iou_mean': float(np.mean(word_ious_aligned)) if word_ious_aligned else 1.0,
        'word_tol1_mean': float(np.mean(word_ious_tol1)) if word_ious_tol1 else 1.0,
        'word_ssim_mean': float(np.mean(word_ssims)) if word_ssims else 1.0,
        'waqf_ious': waqf_ious,
        'rosette_ious': rosette_ious,
        'std_ious': std_ious,
    }

def render_svg_comparison(page_num, raw_db_path, archetypes, waqf_glyphs, qvec_page_items, layout_meta):
    """Génère le SVG côte à côte pour l'inspection visuelle dans audit_604_summary.html."""
    conn_r = sqlite3.connect(f"file:{raw_db_path}?mode=ro", uri=True)
    cur_r = conn_r.cursor()
    raw_rows = cur_r.execute("SELECT line_number, word_position, glyph_uid FROM mushaf_layout WHERE page_number=? ORDER BY line_number ASC, word_position ASC;", (page_num,)).fetchall()
    uids = list({r[2] for r in raw_rows})
    ph = ",".join("?" for _ in uids)
    r_cache = {u: (float(a or 1200), normalize_raw_cmds(pj)) for u, a, pj in cur_r.execute(f"SELECT glyph_uid, advance_width, path_commands FROM raw_glyphs WHERE glyph_uid IN ({ph});", uids).fetchall()}
    conn_r.close()

    raw_items = [{'page': page_num, 'line': l, 'pos': p, 'adv': r_cache[u][0], 'cmds': r_cache[u][1]} for l, p, u in raw_rows if u in r_cache]
    qvec_items = []
    for lno, pos, arch_id, wc, ax, ay in qvec_page_items:
        adv, cmds = archetypes[arch_id]
        full_cmds = list(cmds)
        if wc > 0 and wc in waqf_glyphs:
            full_cmds.extend(translate_cmds(waqf_glyphs[wc], ax, ay))
        qvec_items.append({'page': page_num, 'line': lno, 'pos': pos, 'adv': adv, 'cmds': full_cmds})

    placed_raw, col_w, h_raw = layout_page_items(raw_items)
    placed_qvec, _, h_qvec = layout_page_items(qvec_items, col_w_override=col_w)
    tot_h = max(h_raw, h_qvec)

    def to_svg(placed):
        els = []
        for gx, gy, cmds in placed:
            parts = []
            for c in cmds:
                if c[0] in ("M", "L"): parts.append(f"{c[0]} {c[1]:.1f} {c[2]:.1f}")
                elif c[0] == "Q": parts.append(f"Q {c[1]:.1f} {c[2]:.1f} {c[3]:.1f} {c[4]:.1f}")
                elif c[0] == "C": parts.append(f"C {c[1]:.1f} {c[2]:.1f} {c[3]:.1f} {c[4]:.1f} {c[5]:.1f} {c[6]:.1f}")
                elif c[0] == "Z": parts.append("Z")
            if parts:
                els.append(f'<g transform="translate({gx:.1f},{gy:.1f}) scale(1,-1)"><path d="{" ".join(parts)}" fill="#111" fill-rule="evenodd"/></g>')
        return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="-1500 0 {col_w+3000:.1f} {tot_h:.1f}" style="background:#fdfbf7;">{"".join(els)}</svg>'

    return to_svg(placed_raw), to_svg(placed_qvec)

# =============================================================================
# 6. MAIN
# =============================================================================
def main():
    parser.add_argument("--raw-db", type=str, default=find_file("qcf_raw_extracted.db"))
    parser.add_argument("--opt-db", type=str, default=find_file("qcf_tol_3levels.db"))
    parser.add_argument("--qvec", type=str, default=find_file("qcf4_lite.qvec"))
    parser.add_argument("--workers", type=int, default=0)
    args = parser.parse_args()

    for label, path in [("qcf_raw_extracted.db", args.raw_db), ("qcf_tol_3levels.db", args.opt_db), ("qcf4_lite.qvec", args.qvec)]:
         if not os.path.exists(path):
            print(f"❌ Fichier introuvable : {label} ({path})")
            return

    print("=" * 92)
    print(" 🔬 AUDIT QUANTITATIF GLOBAL SUR LES 604 PAGES (QCF V4 BRUT vs .QVEC v6)")
    print("=" * 92)
    print(f"  • Source QCF V4 (Phase 1) : {args.raw_db}")
    print(f"  • Binaire .qvec testé     : {args.qvec}")

    t0 = time.time()
    print("\n-> [1/4] Chargement & décodage du binaire .qvec...")
    archetypes, waqf_glyphs, qvec_pages = load_qvec_v6(args.qvec)
    print(f"   ✔ {len(archetypes):,} archétypes et {len(qvec_pages)} pages décodés depuis .qvec.")

    print("-> [2/4] Alignement de l'index des 84 109 occurrences...")
    conn_r = sqlite3.connect(f"file:{args.raw_db}?mode=ro", uri=True)
    raw_layout = conn_r.execute("SELECT page_number, line_number, word_position, glyph_uid FROM mushaf_layout ORDER BY page_number ASC, line_number ASC, word_position ASC;").fetchall()
    conn_r.close()

    raw_by_page = {}
    for p, l, pos, uid in raw_layout:
        raw_by_page.setdefault(p, {})[(l, pos)] = uid

    conn_o = sqlite3.connect(f"file:{args.opt_db}?mode=ro", uri=True)
    opt_types = {}
    for p, l, pos, wtype in conn_o.execute("SELECT page_number, line_number, word_position, word_type FROM mushaf_layout_optimized;").fetchall():
        opt_types.setdefault(p, {})[(l, pos)] = wtype
    conn_o.close()

    tasks = []
    for p in range(1, 605):
        p_raw_map = raw_by_page.get(p, {})
        p_type_map = opt_types.get(p, {})
        items = []
        for lno, pos, arch_id, wc, ax, ay in qvec_pages[p]:
            adv, cmds = archetypes[arch_id]
            full_cmds = list(cmds)
            if wc > 0 and wc in waqf_glyphs:
                full_cmds.extend(translate_cmds(waqf_glyphs[wc], ax, ay))
            items.append({
                'line': lno, 'pos': pos,
                'raw_uid': p_raw_map.get((lno, pos)),
                'wtype': p_type_map.get((lno, pos), 'word'),
                'waqf_code': wc,
                'qvec_adv': adv,
                'qvec_cmds': full_cmds
            })
        tasks.append((p, items))

    num_workers = args.workers if args.workers > 0 else max(1, (os.cpu_count() or 4) - 1)
    print(f"-> [3/4] Évaluation parallèle (604 pages + 84 109 mots) sur {num_workers} cœurs...")

    page_results = []
    all_waqf_ious, all_rosette_ious, all_std_ious = [], [], []

    with multiprocessing.Pool(processes=num_workers, initializer=init_worker, initargs=(args.raw_db,)) as pool:
        for idx, res in enumerate(pool.imap_unordered(evaluate_single_page, tasks, chunksize=2)):
            page_results.append(res)
            all_waqf_ious.extend(res.pop('waqf_ious'))
            all_rosette_ious.extend(res.pop('rosette_ious'))
            all_std_ious.extend(res.pop('std_ious'))

            done = idx + 1
            if done % 10 == 0 or done == 604:
                elapsed = time.time() - t0
                rem = (604 - done) * (elapsed / done)
                print(f"   [{done:3d}/604] Page {res['page']:3d} | SSIM Page: {res['page_ssim']:.4f} | IoU±1px: {res['page_tol1']*100:.1f}% | Word IoU: {res['word_iou_mean']*100:.1f}% | Reste: ~{rem:.0f}s   ", end="\r", flush=True)

    page_results.sort(key=lambda r: r['page'])
    total_time = time.time() - t0
    print("\n" + "─" * 92)

    # Agrégation globale
    p_ssims = np.array([r['page_ssim'] for r in page_results])
    p_ious = np.array([r['page_iou'] for r in page_results])
    p_tol1 = np.array([r['page_tol1'] for r in page_results])
    p_tol2 = np.array([r['page_tol2'] for r in page_results])
    w_ious = np.array([r['word_iou_mean'] for r in page_results])
    w_tol1 = np.array([r['word_tol1_mean'] for r in page_results])
    w_ssims = np.array([r['word_ssim_mean'] for r in page_results])

    print("=" * 92)
    print(f" 📊 RÉSULTATS OFFICIELS DE L'AUDIT GLOBAL (604 PAGES EN {total_time:.1f}s)")
    print("=" * 92)
    print(f"  [NIVEAU MOT-À-MOT — ~84 109 occurrences centrées]")
    print(f"    • Word Shape IoU (Exact 0px)     : {np.mean(w_ious)*100:.2f}% (Médiane: {np.median(w_ious)*100:.2f}%)")
    print(f"    • Word Shape F1/IoU (±1 px)      : {np.mean(w_tol1)*100:.2f}%")
    print(f"    • Word SSIM moyen                : {np.mean(w_ssims):.4f}")
    if all_std_ious:
        print(f"      ├─ Mots standards ({len(all_std_ious):,})     : IoU {np.mean(all_std_ious)*100:.2f}%")
    if all_waqf_ious:
        print(f"      ├─ Mots avec Waqf ({len(all_waqf_ious):,})      : IoU {np.mean(all_waqf_ious)*100:.2f}%")
    if all_rosette_ious:
        print(f"      └─ Rosaces versets ({len(all_rosette_ious):,})    : IoU {np.mean(all_rosette_ious)*100:.2f}%")
    print("─" * 92)
    print(f"  [NIVEAU PLEINE PAGE — 604 pages complètes à 800×1280 px]")
    print(f"    • Full-Page SSIM (Wang 2004)     : {np.mean(p_ssims):.4f} (Min: {np.min(p_ssims):.4f} | Méd: {np.median(p_ssims):.4f} | Max: {np.max(p_ssims):.4f})")
    print(f"    • Full-Page IoU (Exact 0px)      : {np.mean(p_ious)*100:.2f}% (Min: {np.min(p_ious)*100:.2f}% | Max: {np.max(p_ious)*100:.2f}%)")
    print(f"    • Full-Page Score (±1 px tol.)   : {np.mean(p_tol1)*100:.2f}% (Médiane: {np.median(p_tol1)*100:.2f}%)")
    print(f"    • Full-Page Score (±2 px tol.)   : {np.mean(p_tol2)*100:.2f}% (Médiane: {np.median(p_tol2)*100:.2f}%)")
    print("=" * 92)

    # Export CSV
    csv_path = os.path.join(SCRIPT_DIR, "audit_604_results.csv")
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["page", "word_count", "page_ssim", "page_iou_exact", "page_tol_1px", "page_tol_2px", "word_iou_mean", "word_tol_1px_mean", "word_ssim_mean"])
        for r in page_results:
            writer.writerow([r['page'], r['word_count'], f"{r['page_ssim']:.5f}", f"{r['page_iou']:.5f}", f"{r['page_tol1']:.5f}", f"{r['page_tol2']:.5f}", f"{r['word_iou_mean']:.5f}", f"{r['word_tol1_mean']:.5f}", f"{r['word_ssim_mean']:.5f}"])

    # Export HTML (3 pires pages + 3 meilleures pages + Page 2, 76, 250, 604)
    print("-> [4/4] Génération du rapport HTML d'inspection (audit_604_summary.html)...")
    by_ssim = sorted(page_results, key=lambda r: r['page_ssim'])
    inspect_pages = []
    seen_p = set()
    for r in by_ssim[:3] + by_ssim[-2:] + [r for r in page_results if r['page'] in (2, 76, 250, 604)]:
        if r['page'] not in seen_p:
            seen_p.add(r['page'])
            inspect_pages.append(r)

    cards = []
    for r in inspect_pages:
        svg_raw, svg_qvec = render_svg_comparison(r['page'], args.raw_db, archetypes, waqf_glyphs, qvec_pages[r['page']], opt_types.get(r['page'], {}))
        cards.append(f"""
        <div style="background:#1e293b;border:1px solid #334155;border-radius:12px;margin-bottom:24px;overflow:hidden;">
            <div style="padding:12px 18px;background:#162032;display:flex;justify-content:space-between;font-size:13px;">
                <strong>Page {r['page']} ({r['word_count']} mots)</strong>
                <span>Page SSIM: <strong>{r['page_ssim']:.4f}</strong> | IoU±1px: <strong>{r['page_tol1']*100:.1f}%</strong> | Word IoU: <strong>{r['word_iou_mean']*100:.1f}%</strong></span>
            </div>
            <div style="display:grid;grid-template-columns:1fr 1fr;gap:16px;padding:16px;">
                <div style="background:#fdfbf7;border-radius:8px;padding:10px;"><div style="color:#475569;font-size:11px;font-weight:bold;margin-bottom:6px;">ORIGINAL QCF V4 BRUT (Phase 1)</div>{svg_raw}</div>
                <div style="background:#fdfbf7;border-radius:8px;padding:10px;"><div style="color:#16a34a;font-size:11px;font-weight:bold;margin-bottom:6px;">BINAIRE QVEC v6 (Décodé)</div>{svg_qvec}</div>
            </div>
        </div>""")

    html_path = os.path.join(SCRIPT_DIR, "audit_604_summary.html")
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(f"""<!DOCTYPE html><html lang="fr"><head><meta charset="UTF-8"><title>Audit Global 604 Pages Q-Vector</title></head>
        <body style="background:#0b1120;color:#f8fafc;font-family:sans-serif;padding:24px;">
            <h1 style="color:#38bdf8;">📊 AUDIT QUANTITATIF GLOBAL (604 PAGES) — QCF V4 vs QVEC v6</h1>
            <p style="color:#94a3b8;">Page SSIM moyen: <strong>{np.mean(p_ssims):.4f}</strong> | Page IoU ±1px: <strong>{np.mean(p_tol1)*100:.2f}%</strong> | Word Shape IoU moyen: <strong>{np.mean(w_ious)*100:.2f}%</strong></p>
            {''.join(cards)}
        </body></html>""")

    print(f"✔ CSV exporté     : {os.path.basename(csv_path)}")
    print(f"✔ Visuel généré   : {os.path.basename(html_path)}")

if __name__ == "__main__":
    main()