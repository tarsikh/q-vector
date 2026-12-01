"""
build_two_databases.py - Génération des bases de données
Routage strict et inviolable : on applique EXACTEMENT l'algorithme
qui a servi à la validation visuelle pour chaque sous-groupe de mots.
Projet Q-Vector.
"""

import sqlite3
import json
import os
import shutil
import re
import time

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.abspath(os.path.join(SCRIPT_DIR, ".."))
SOURCE_DB = os.path.join(ROOT_DIR, "qcf_optimized.db")
DB_ZERO = os.path.join(ROOT_DIR, "qcf_tol_zero.db")
DB_3LEVELS = os.path.join(ROOT_DIR, "qcf_tol_3levels.db")

ALL_72_IDS = set([
    98, 99, 928, 974, 975, 1846, 2484, 3047, 3113, 4012, 4613, 5025, 5117,
    5350, 5394, 5941, 6278, 6797, 7573, 7909, 8987, 9320, 9321, 9336, 9405,
    9877, 9904, 9981, 10051, 10380, 10568, 10700, 11406, 11432, 11791, 12737,
    12933, 14481, 14524, 14653, 14981, 14998, 16410, 16659, 17000, 17642,
    18267, 19178, 19202, 19964, 20173, 20638, 20728, 20801, 21344, 21460,
    21676, 21732, 21755, 21795, 22374, 22532, 22824, 23585, 24224, 24245,
    24788, 24852, 25061, 25195, 25800, 26143
])

# Tes 33 mots strictement validés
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
        if cmd[0] in ("M", "L"):
            xs.append(cmd[1]); ys.append(cmd[2])
        elif cmd[0] == "Q":
            xs.extend([cmd[1], cmd[3]]); ys.extend([cmd[2], cmd[4]])
    if not xs: return 0, 0, 0, 0
    return min(xs), min(ys), max(xs), max(ys)

def count_points(cmds):
    return sum(1 for c in cmds if c[0] in ("L", "Q", "M"))

# =============================================================================
# ÉTAGE 1 : LES 2 867 MOTS (CODE EXACT DU CURATION TOOL)
# =============================================================================
def solve_the_2867_words(all_contours, waqf_char):
    if len(all_contours) <= 1: return all_contours, []
    bboxes = [get_contour_bbox(c) for c in all_contours]
    word_x_min = min(b[0] for b in bboxes)
    word_x_max = max(b[2] for b in bboxes)
    word_w = word_x_max - word_x_min

    left_zone_limit = word_x_min + (0.58 * word_w if word_w > 1200.0 else word_w)
    waqf_indices = set()

    if waqf_char == 'ۚ':
        jim_cand = [i for i, b in enumerate(bboxes) if (b[3]-b[1]) >= 380.0 and (b[2]-b[0]) >= 280.0 and b[1] >= 800.0 and ((b[0]+b[2])/2) <= left_zone_limit]
        if jim_cand:
            jim_cand.sort(key=lambda i: bboxes[i][3], reverse=True)
            j_idx = jim_cand[0]
            waqf_indices.add(j_idx)
            jx1, jy1, jx2, jy2 = bboxes[j_idx]
            for i, b in enumerate(bboxes):
                if i == j_idx: continue
                if (b[2]-b[0]) <= 320.0 and (b[3]-b[1]) <= 320.0:
                    cx = (b[0]+b[2])/2.0; cy = (b[1]+b[3])/2.0
                    if (jx1 - 60 <= cx <= jx2 + 60) and (jy1 <= cy <= jy2):
                        waqf_indices.add(i); break
    elif waqf_char == 'ۖ':
        sale_cand = [i for i, b in enumerate(bboxes) if (b[2]-b[0]) >= 400.0 and (b[3]-b[1]) >= 280.0 and b[1] >= 700.0 and ((b[0]+b[2])/2) <= left_zone_limit]
        if sale_cand:
            sale_cand.sort(key=lambda i: bboxes[i][3], reverse=True)
            s_idx = sale_cand[0]; waqf_indices.add(s_idx)
            sx1, sy1, sx2, sy2 = bboxes[s_idx]
            for i, b in enumerate(bboxes):
                if i == s_idx: continue
                cx = (b[0]+b[2])/2.0; cy = (b[1]+b[3])/2.0
                if (sx1 <= cx <= sx2) and (sy1 <= cy <= sy2):
                    waqf_indices.add(i)
    elif waqf_char == 'ۗ':
        qale_cand = [i for i, b in enumerate(bboxes) if (b[2]-b[0]) >= 400.0 and (b[3]-b[1]) >= 400.0 and b[1] >= 800.0 and ((b[0]+b[2])/2) <= left_zone_limit]
        if qale_cand:
            qale_cand.sort(key=lambda i: bboxes[i][3], reverse=True)
            q_idx = qale_cand[0]; waqf_indices.add(q_idx)
            qx1, qy1, qx2, qy2 = bboxes[q_idx]
            bcx = (qx1 + qx2) / 2.0
            for i, b in enumerate(bboxes):
                if i == q_idx: continue
                if (b[2]-b[0]) <= 350.0 and (b[3]-b[1]) <= 350.0 and b[1] >= qy2 - 320.0:
                    if abs((b[0]+b[2])/2.0 - bcx) <= 450.0:
                        waqf_indices.add(i)
    elif waqf_char == 'ۛ':
        dot_cand = [i for i, b in enumerate(bboxes) if (b[2]-b[0]) <= 320.0 and (b[3]-b[1]) <= 320.0 and b[1] >= 900.0 and ((b[0]+b[2])/2) <= left_zone_limit]
        if len(dot_cand) >= 3:
            dot_cand.sort(key=lambda i: bboxes[i][3], reverse=True)
            top_cx = (bboxes[dot_cand[0]][0] + bboxes[dot_cand[0]][2]) / 2.0
            for i in dot_cand:
                if len(waqf_indices) >= 3: break
                cx = (bboxes[i][0] + bboxes[i][2]) / 2.0
                if abs(cx - top_cx) <= 450.0:
                    waqf_indices.add(i)
    elif waqf_char == 'ۘ':
        mim_cand = [i for i, b in enumerate(bboxes) if (b[2]-b[0]) <= 550.0 and (b[3]-b[1]) <= 550.0 and b[1] >= 850.0 and ((b[0]+b[2])/2) <= left_zone_limit]
        if mim_cand:
            mim_cand.sort(key=lambda i: bboxes[i][3], reverse=True)
            waqf_indices.add(mim_cand[0])

    if not waqf_indices:
        top_i = max(range(len(all_contours)), key=lambda i: bboxes[i][3])
        waqf_indices.add(top_i)

    return [c for idx, c in enumerate(all_contours) if idx not in waqf_indices], [c for idx, c in enumerate(all_contours) if idx in waqf_indices]

# =============================================================================
# ÉTAGE 2 : LES 39 MOTS INTERMÉDIAIRES (CODE EXACT V4)
# =============================================================================
def solve_the_39_words(all_contours, waqf_char):
    if len(all_contours) <= 1: return all_contours, []
    bboxes = [get_contour_bbox(c) for c in all_contours]
    word_x_min = min(b[0] for b in bboxes)
    word_x_max = max(b[2] for b in bboxes)
    word_w = word_x_max - word_x_min
    right_limit_x = word_x_min + (0.68 * word_w if word_w > 1200.0 else word_w)

    eligible_indices = []
    for idx, (x1, y1, x2, y2) in enumerate(bboxes):
        w = x2 - x1; h = y2 - y1; cx = (x1 + x2) / 2.0
        if (w / max(h, 1.0)) > 1.85 and w > 500.0: continue
        if y1 < 1100.0 or cx > right_limit_x: continue
        if w < 1250.0 and h < 1150.0:
            eligible_indices.append((idx, y2, y1, cx))

    if not eligible_indices: return all_contours, []

    eligible_indices.sort(key=lambda item: item[1], reverse=True)
    top_idx = eligible_indices[0][0]
    top_y_max = eligible_indices[0][1]
    top_cx = eligible_indices[0][3]

    span_y = {'ۛ': 700.0, 'ۘ': 580.0, 'ۗ': 1000.0, 'ۚ': 950.0, 'ۖ': 950.0}.get(waqf_char, 750.0)
    max_allowed = {'ۛ': 3, 'ۗ': 3, 'ۘ': 2, 'ۚ': 2, 'ۖ': 2}.get(waqf_char, 2)

    altitude_floor = top_y_max - span_y
    waqf_candidates = [idx for idx, y2, y1, cx in eligible_indices if y2 >= altitude_floor and abs(cx - top_cx) < 650.0]

    waqf_indices = set(waqf_candidates[:max_allowed])
    waqf_indices.add(top_idx)

    return [c for idx, c in enumerate(all_contours) if idx not in waqf_indices], [c for idx, c in enumerate(all_contours) if idx in waqf_indices]

# =============================================================================
# ÉTAGE 3 : LES 33 DERNIERS MOTS (ANCRAGE TERMINAL STRICT)
# =============================================================================
def solve_the_33_words(all_contours, waqf_char):
    if len(all_contours) <= 1: return [], all_contours
    bboxes = [get_contour_bbox(c) for c in all_contours]
    baseline_c = [i for i, b in enumerate(bboxes) if b[1] <= 600.0]
    term_left_x = min(bboxes[i][0] for i in baseline_c) if baseline_c else min(b[0] for b in bboxes)
    waqf_zone_right = term_left_x + 900.0
    waqf_indices = set()

    if waqf_char == 'ۚ':
        cand = [i for i, b in enumerate(bboxes) if b[1] >= 750.0 and (b[3]-b[1]) >= 340.0 and (b[2]-b[0]) >= 280.0 and b[0] <= waqf_zone_right]
        if cand:
            cand.sort(key=lambda i: bboxes[i][3], reverse=True)
            j_idx = cand[0]; waqf_indices.add(j_idx)
            jx1, jy1, jx2, jy2 = bboxes[j_idx]
            for i, b in enumerate(bboxes):
                if i == j_idx: continue
                cx = (b[0]+b[2])/2.0; cy = (b[1]+b[3])/2.0
                if (b[2]-b[0]) <= 320.0 and (b[3]-b[1]) <= 320.0:
                    if (jx1 - 40 <= cx <= jx2 + 40) and (jy1 - 40 <= cy <= jy2 + 40):
                        waqf_indices.add(i); break
    elif waqf_char == 'ۖ':
        cand = [i for i, b in enumerate(bboxes) if b[1] >= 650.0 and (b[2]-b[0]) >= 380.0 and (b[3]-b[1]) >= 260.0 and b[0] <= waqf_zone_right]
        if cand:
            cand.sort(key=lambda i: bboxes[i][3], reverse=True)
            s_idx = cand[0]; waqf_indices.add(s_idx)
            sx1, sy1, sx2, sy2 = bboxes[s_idx]
            for i, b in enumerate(bboxes):
                if i == s_idx: continue
                cx = (b[0]+b[2])/2.0; cy = (b[1]+b[3])/2.0
                if (sx1 <= cx <= sx2) and (sy1 <= cy <= sy2):
                    waqf_indices.add(i)
    elif waqf_char == 'ۗ':
        cand = [i for i, b in enumerate(bboxes) if b[1] >= 750.0 and (b[2]-b[0]) >= 380.0 and (b[3]-b[1]) >= 380.0 and b[0] <= waqf_zone_right]
        if cand:
            cand.sort(key=lambda i: bboxes[i][3], reverse=True)
            q_idx = cand[0]; waqf_indices.add(q_idx)
            qx1, qy1, qx2, qy2 = bboxes[q_idx]
            bcx = (qx1 + qx2) / 2.0
            dots = [i for i, b in enumerate(bboxes) if i != q_idx and (b[2]-b[0]) <= 350.0 and (b[3]-b[1]) <= 350.0 and b[1] >= qy2 - 350.0 and abs((b[0]+b[2])/2.0 - bcx) < 500.0]
            dots.sort(key=lambda i: bboxes[i][3], reverse=True)
            for d in dots[:2]: waqf_indices.add(d)
    elif waqf_char == 'ۘ':
        cand = [i for i, b in enumerate(bboxes) if b[1] >= 850.0 and (b[2]-b[0]) <= 600.0 and (b[3]-b[1]) <= 650.0 and b[0] <= waqf_zone_right]
        if cand:
            cand.sort(key=lambda i: bboxes[i][3], reverse=True)
            waqf_indices.add(cand[0])
    elif waqf_char == 'ۛ':
        dots = [i for i, b in enumerate(bboxes) if (b[2]-b[0]) <= 350.0 and (b[3]-b[1]) <= 350.0 and b[0] <= waqf_zone_right]
        dots.sort(key=lambda i: bboxes[i][3], reverse=True)
        waqf_indices = set(dots[:3])

    if not waqf_indices:
        cand = [i for i, b in enumerate(bboxes) if b[0] <= waqf_zone_right]
        waqf_indices = set([max(cand if cand else range(len(all_contours)), key=lambda i: bboxes[i][3])])

    return [c for idx, c in enumerate(all_contours) if idx not in waqf_indices], [c for idx, c in enumerate(all_contours) if idx in waqf_indices]


# =============================================================================
# ALGORITHME DE QUANTIFICATION 3 NIVEAUX (COURT / MOYEN / LONG)
# =============================================================================
def cluster_into_3levels(variants):
    if len(variants) <= 3:
        return {v[0]: v[0] for v in variants}

    variants.sort(key=lambda v: v[1])
    w_min = variants[0][1]
    w_max = variants[-1][1]

    if (w_max - w_min) / max(w_min, 1.0) < 0.06:
        best = max(variants, key=lambda v: v[2])
        return {v[0]: best[0] for v in variants}

    step = (w_max - w_min) / 3.0
    t1 = w_min + step
    t2 = w_min + 2 * step

    b_court = [v for v in variants if v[1] <= t1]
    b_moyen = [v for v in variants if t1 < v[1] <= t2]
    b_long  = [v for v in variants if v[1] > t2]

    mapping = {}
    for bucket in [b_court, b_moyen, b_long]:
        if not bucket: continue
        canonical = max(bucket, key=lambda v: v[2])
        for v in bucket:
            mapping[v[0]] = canonical[0]

    return mapping

def main():
    t0 = time.time()
    print("=" * 85)
    print(" GÉNÉRATION DES DEUX BASES COMPARATIVES (Routage strict et certifié)")
    print("=" * 85)

    print("-> [1/4] Chirurgie du Waqf certifiée sur les 2 939 mots...")
    conn = sqlite3.connect(SOURCE_DB)
    cur = conn.cursor()
    cur.execute("""
        SELECT archetype_id, text_content, optimized_path_commands, advance_width, bbox_width, bbox_height, num_contours
        FROM archetype_glyphs ORDER BY archetype_id ASC;
    """)
    all_glyphs = cur.fetchall()

    cur.execute("SELECT archetype_id, COUNT(*) FROM mushaf_layout_optimized GROUP BY archetype_id;")
    usage_counts = dict(cur.fetchall())
    conn.close()

    cleaned_glyphs = []
    waqf_anchors = []
    counters = {"2867": 0, "39": 0, "33": 0}

    for r in all_glyphs:
        gid, text, cmds_json, adv_w, bw, bh, nc = r
        if text and re.search(WAQF_REGEX, text):
            match = re.search(WAQF_REGEX, text)
            char = match.group(0)
            cmds = json.loads(cmds_json)
            contours = split_into_contours(cmds)

            # ROUTAGE CHIRURGICAL CERTIFIÉ INVIOLABLE
            if gid in SPECIAL_33_IDS:
                base_c, waqf_c = solve_the_33_words(contours, char)
                counters["33"] += 1
            elif gid in MIDDLE_39_IDS:
                base_c, waqf_c = solve_the_39_words(contours, char)
                counters["39"] += 1
            else:
                base_c, waqf_c = solve_the_2867_words(contours, char)
                counters["2867"] += 1

            if waqf_c:
                w_xs, w_ys = [], []
                for c in waqf_c:
                    x1, y1, x2, y2 = get_contour_bbox(c)
                    w_xs.extend([x1, x2]); w_ys.extend([y1, y2])
                ax = (min(w_xs) + max(w_xs)) / 2.0
                ay = min(w_ys)
            else:
                ax, ay = adv_w / 2.0, 2000.0

            waqf_anchors.append((gid, char, float(round(ax, 1)), float(round(ay, 1))))

            cleaned_cmds = [cmd for c in base_c for cmd in c]
            pts = count_points(cleaned_cmds)
            pure_text = re.sub(WAQF_REGEX, '', text)
            cleaned_glyphs.append((gid, pure_text, json.dumps(cleaned_cmds, separators=(",", ":")), adv_w, bw, bh, len(base_c), pts))
        else:
            pts = count_points(json.loads(cmds_json))
            cleaned_glyphs.append((gid, text, cmds_json, adv_w, bw, bh, nc, pts))

    print(f"   • {counters['2867']} traités avec l'Outil de Curation.")
    print(f"   • {counters['39']} traités avec le Script V4.")
    print(f"   • {counters['33']} traités avec l'Ancrage Terminal.")

    # =========================================================================
    # BASE 1 : qcf_tol_zero.db (Tolérance Zéro)
    # =========================================================================
    print("-> [2/4] Création de la Base 1 : qcf_tol_zero.db (Tolérance Zéro)...")
    if os.path.exists(DB_ZERO): os.remove(DB_ZERO)
    shutil.copy2(SOURCE_DB, DB_ZERO)

    conn_z = sqlite3.connect(DB_ZERO)
    cur_z = conn_z.cursor()
    cur_z.execute("PRAGMA journal_mode = WAL;")
    cur_z.execute("PRAGMA synchronous = OFF;")

    cur_z.execute("DROP TABLE IF EXISTS waqf_anchors;")
    cur_z.execute("CREATE TABLE waqf_anchors (archetype_id INTEGER PRIMARY KEY, waqf_char TEXT, anchor_x REAL, anchor_y REAL);")
    cur_z.executemany("INSERT INTO waqf_anchors VALUES (?, ?, ?, ?);", waqf_anchors)

    cur_z.executemany("""
        UPDATE archetype_glyphs 
        SET text_content = ?, optimized_path_commands = ?, num_points = ?
        WHERE archetype_id = ?;
    """, [(g[1], g[2], g[7], g[0]) for g in cleaned_glyphs])

    seen_zero = {}
    remap_zero = {}
    del_zero = []
    for g in cleaned_glyphs:
        gid, text, _, adv_w, _, _, _, _ = g
        if not text: continue
        key = (text, round(adv_w, 0))
        if key in seen_zero:
            remap_zero[gid] = seen_zero[key]
            del_zero.append(gid)
        else:
            seen_zero[key] = gid

    cur_z.execute("SELECT word_id, archetype_id FROM mushaf_layout_optimized;")
    layout_z = cur_z.fetchall()
    cur_z.executemany("UPDATE mushaf_layout_optimized SET archetype_id = ? WHERE word_id = ?;",
        [(remap_zero[r[1]], r[0]) for r in layout_z if r[1] in remap_zero]
    )
    if del_zero:
        cur_z.execute(f"DELETE FROM archetype_glyphs WHERE archetype_id IN ({','.join(map(str, del_zero))});")
    conn_z.commit()

    cur_z.execute("SELECT COUNT(*) FROM archetype_glyphs;")
    count_z = cur_z.fetchone()[0]
    conn_z.close()
    print(f"   ✔ Base 1 prête : {count_z:,} archétypes conservés (Zéro perte de tracé).")

    # =========================================================================
    # BASE 2 : qcf_tol_3levels.db (3 Niveaux : Court/Moyen/Long)
    # =========================================================================
    print("-> [3/4] Création de la Base 2 : qcf_tol_3levels.db (Court, Moyen, Long)...")
    if os.path.exists(DB_3LEVELS): os.remove(DB_3LEVELS)
    shutil.copy2(SOURCE_DB, DB_3LEVELS)

    conn_3 = sqlite3.connect(DB_3LEVELS)
    cur_3 = conn_3.cursor()
    cur_3.execute("PRAGMA journal_mode = WAL;")
    cur_3.execute("PRAGMA synchronous = OFF;")

    cur_3.execute("DROP TABLE IF EXISTS waqf_anchors;")
    cur_3.execute("CREATE TABLE waqf_anchors (archetype_id INTEGER PRIMARY KEY, waqf_char TEXT, anchor_x REAL, anchor_y REAL);")
    cur_3.executemany("INSERT INTO waqf_anchors VALUES (?, ?, ?, ?);", waqf_anchors)

    cur_3.executemany("""
        UPDATE archetype_glyphs 
        SET text_content = ?, optimized_path_commands = ?, num_points = ?
        WHERE archetype_id = ?;
    """, [(g[1], g[2], g[7], g[0]) for g in cleaned_glyphs])

    by_text = {}
    for g in cleaned_glyphs:
        gid, text, _, adv_w, _, _, _, _ = g
        if not text: continue
        by_text.setdefault(text, []).append((gid, adv_w, usage_counts.get(gid, 0)))

    remap_3l = {}
    del_3l = []
    for text, variants in by_text.items():
        mapping = cluster_into_3levels(variants)
        for old_id, canon_id in mapping.items():
            if old_id != canon_id:
                remap_3l[old_id] = canon_id
                del_3l.append(old_id)

    cur_3.execute("SELECT word_id, archetype_id FROM mushaf_layout_optimized;")
    layout_3 = cur_3.fetchall()
    cur_3.executemany("UPDATE mushaf_layout_optimized SET archetype_id = ? WHERE word_id = ?;",
        [(remap_3l[r[1]], r[0]) for r in layout_3 if r[1] in remap_3l]
    )
    if del_3l:
        cur_3.execute(f"DELETE FROM archetype_glyphs WHERE archetype_id IN ({','.join(map(str, del_3l))});")
    conn_3.commit()

    cur_3.execute("SELECT COUNT(*) FROM archetype_glyphs;")
    count_3l = cur_3.fetchone()[0]
    conn_3.close()
    print(f"   ✔ Base 2 prête : {count_3l:,} archétypes conservés (3 niveaux max par mot).")

    total_time = time.time() - t0
    print("-" * 85)
    print(f"✅ LES DEUX BASES SONT COMPILÉES ET PRÊTES EN {total_time:.2f}s !")
    print(f"  • Base 1 (Tolérance Zéro)    : {count_z:,} archétypes  -> qcf_tol_zero.db")
    print(f"  • Base 2 (3 Niveaux Kashida) : {count_3l:,} archétypes  -> qcf_tol_3levels.db")
    print("=" * 85)

if __name__ == "__main__":
    main()