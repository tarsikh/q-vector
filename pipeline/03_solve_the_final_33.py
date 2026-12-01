"""
solve_the_final_33.py - Résolveur chirurgical des 33 derniers mots du Coran
Ancrage terminal strict sur la lettre gauche : neutralise les Alifs médians et préserve l'Iqlāb.
Projet Q-Vector.
"""

import sqlite3
import json
import os
import re

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.abspath(os.path.join(SCRIPT_DIR, ".."))
OPT_DB = os.path.join(ROOT_DIR, "qcf_optimized.db")
OUTPUT_HTML = os.path.join(SCRIPT_DIR, "final_33_gallery.html")

FINAL_33_IDS = [
    975, 4012, 5117, 5941, 6278, 7909, 9320, 9321, 9904, 10380, 11406, 12933,
    14481, 14981, 14998, 16410, 16659, 17000, 17642, 18267, 19178, 20173,
    20638, 20728, 20801, 21344, 22374, 22532, 22824, 24224, 24245, 24788, 25800
]

WAQF_REGEX = r'[ۖۗۘۙۚۛ]'

def split_into_contours(commands):
    contours = []
    curr = []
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

def solve_final_word(all_contours, waqf_char, arch_id):
    if len(all_contours) <= 1:
        return [], all_contours

    bboxes = [get_contour_bbox(c) for c in all_contours]
    
    # Repérage des contours sur la ligne de base (corps des lettres)
    baseline_c = [i for i, b in enumerate(bboxes) if b[1] <= 600.0]
    if baseline_c:
        # La lettre terminale est celle qui est le plus à GAUCHE sur la ligne de base
        term_left_x = min(bboxes[i][0] for i in baseline_c)
    else:
        term_left_x = min(b[0] for b in bboxes)

    # Le Waqf se situe au-dessus de cette lettre terminale gauche (marge max de 850 UPM)
    waqf_zone_right = term_left_x + 900.0

    waqf_indices = set()

    # RÈGLE 1 : Jīm ۚ (ex: #975 الأرض, #14481 بالأمس, #24224 جدلا)
    if waqf_char == 'ۚ':
        # Cherche le corps du Jim au-dessus de la lettre terminale (H >= 340, W >= 280)
        cand = [i for i, b in enumerate(bboxes) if b[1] >= 750.0 and (b[3]-b[1]) >= 340.0 and (b[2]-b[0]) >= 280.0 and b[0] <= waqf_zone_right]
        if cand:
            cand.sort(key=lambda i: bboxes[i][3], reverse=True)
            j_idx = cand[0]
            waqf_indices.add(j_idx)
            jx1, jy1, jx2, jy2 = bboxes[j_idx]

            # Son point intérieur (STRICTEMENT dans sa cavité, la Damma et l'Iqlāb restent noirs !)
            for i, b in enumerate(bboxes):
                if i == j_idx: continue
                cx = (b[0]+b[2])/2.0; cy = (b[1]+b[3])/2.0
                if (b[2]-b[0]) <= 320.0 and (b[3]-b[1]) <= 320.0:
                    if (jx1 - 40 <= cx <= jx2 + 40) and (jy1 - 40 <= cy <= jy2 + 40):
                        waqf_indices.add(i)
                        break

    # RÈGLE 2 : Ṣalē ۖ (ex: #21460 بالأمس)
    elif waqf_char == 'ۖ':
        cand = [i for i, b in enumerate(bboxes) if b[1] >= 650.0 and (b[2]-b[0]) >= 380.0 and (b[3]-b[1]) >= 260.0 and b[0] <= waqf_zone_right]
        if cand:
            cand.sort(key=lambda i: bboxes[i][3], reverse=True)
            s_idx = cand[0]
            waqf_indices.add(s_idx)
            sx1, sy1, sx2, sy2 = bboxes[s_idx]
            for i, b in enumerate(bboxes):
                if i == s_idx: continue
                cx = (b[0]+b[2])/2.0; cy = (b[1]+b[3])/2.0
                if (sx1 <= cx <= sx2) and (sy1 <= cy <= sy2):
                    waqf_indices.add(i)

    # RÈGLE 3 : Qalē ۗ (ex: #4012 البأس, #22532 جنة)
    elif waqf_char == 'ۗ':
        cand = [i for i, b in enumerate(bboxes) if b[1] >= 750.0 and (b[2]-b[0]) >= 380.0 and (b[3]-b[1]) >= 380.0 and b[0] <= waqf_zone_right]
        if cand:
            cand.sort(key=lambda i: bboxes[i][3], reverse=True)
            q_idx = cand[0]
            waqf_indices.add(q_idx)
            qx1, qy1, qx2, qy2 = bboxes[q_idx]
            bcx = (qx1 + qx2) / 2.0
            dots = [i for i, b in enumerate(bboxes) if i != q_idx and (b[2]-b[0]) <= 350.0 and (b[3]-b[1]) <= 350.0 and b[1] >= qy2 - 350.0 and abs((b[0]+b[2])/2.0 - bcx) < 500.0]
            dots.sort(key=lambda i: bboxes[i][3], reverse=True)
            for d in dots[:2]: waqf_indices.add(d)

    # RÈGLE 4 : Mīm ۘ
    elif waqf_char == 'ۘ':
        cand = [i for i, b in enumerate(bboxes) if b[1] >= 850.0 and (b[2]-b[0]) <= 600.0 and (b[3]-b[1]) <= 650.0 and b[0] <= waqf_zone_right]
        if cand:
            cand.sort(key=lambda i: bboxes[i][3], reverse=True)
            waqf_indices.add(cand[0])

    # RÈGLE 5 : Mu'ānaqah ۛ
    elif waqf_char == 'ۛ':
        dots = [i for i, b in enumerate(bboxes) if (b[2]-b[0]) <= 350.0 and (b[3]-b[1]) <= 350.0 and b[0] <= waqf_zone_right]
        dots.sort(key=lambda i: bboxes[i][3], reverse=True)
        waqf_indices = set(dots[:3])

    if not waqf_indices:
        cand = [i for i, b in enumerate(bboxes) if b[0] <= waqf_zone_right]
        waqf_indices = set([max(cand if cand else range(len(all_contours)), key=lambda i: bboxes[i][3])])

    base_c = [c for idx, c in enumerate(all_contours) if idx not in waqf_indices]
    waqf_c = [c for idx, c in enumerate(all_contours) if idx in waqf_indices]

    return base_c, waqf_c

def contours_to_svg_d(contours):
    d_parts = []
    for c in contours:
        for cmd in c:
            op = cmd[0]
            if op == "M": d_parts.append(f"M {cmd[1]} {cmd[2]}")
            elif op == "L": d_parts.append(f"L {cmd[1]} {cmd[2]}")
            elif op == "Q": d_parts.append(f"Q {cmd[1]} {cmd[2]} {cmd[3]} {cmd[4]}")
            elif op == "Z": d_parts.append("Z")
    return " ".join(d_parts)

def get_glyph_bounds(commands):
    xs, ys = [], []
    for c in commands:
        if c[0] in ("M", "L"):
            xs.append(c[1]); ys.append(c[2])
        elif c[0] == "Q":
            xs.extend([c[1], c[3]]); ys.extend([c[2], c[4]])
    if not xs: return 0, 0, 1000, 1000
    return min(xs), min(ys), max(xs), max(ys)

def main():
    conn = sqlite3.connect(OPT_DB)
    cur = conn.cursor()

    cur.execute("""
        SELECT archetype_id, text_content, optimized_path_commands, advance_width
        FROM archetype_glyphs
        WHERE archetype_id IN ({})
        ORDER BY archetype_id ASC;
    """.format(",".join(map(str, FINAL_33_IDS))))
    glyphs = cur.fetchall()
    conn.close()

    cards_html = []
    for gid, text, cmds_json, adv_w in glyphs:
        all_cmds = json.loads(cmds_json)
        all_contours = split_into_contours(all_cmds)

        match = re.search(WAQF_REGEX, text)
        waqf_char = match.group(0) if match else 'ۚ'

        base_c, waqf_c = solve_final_word(all_contours, waqf_char, gid)

        d_base = contours_to_svg_d(base_c)
        d_waqf = contours_to_svg_d(waqf_c)

        min_x, min_y, max_x, max_y = get_glyph_bounds(all_cmds)
        w_box = max(1.0, max_x - min_x)
        h_box = max(1.0, max_y - min_y)

        pad_x = w_box * 0.08
        pad_y = h_box * 0.08
        vb_x = min_x - pad_x
        vb_y = -(max_y + pad_y)
        vb_w = w_box + 2 * pad_x
        vb_h = h_box + 2 * pad_y

        n_waqf = len(waqf_c)

        card = f"""
        <div class="card">
          <div class="card-header">
            <span class="card-id">#{gid}</span>
            <span class="card-text">{text}</span>
            <span class="badge">{waqf_char} ({n_waqf} contours)</span>
          </div>
          <div class="card-body">
            <svg viewBox="{vb_x:.1f} {vb_y:.1f} {vb_w:.1f} {vb_h:.1f}" width="100%" height="100%">
              <g transform="scale(1, -1)">
                <!-- MOT DE BASE EN NOIR -->
                <path d="{d_base}" fill="#0F172A" />
                <!-- WAQF EXTRAIT EN ROUGE -->
                <path d="{d_waqf}" fill="#DC2626" />
              </g>
            </svg>
          </div>
        </div>
        """
        cards_html.append(card)

    html_content = f"""<!DOCTYPE html>
<html lang="fr">
<head>
  <meta charset="UTF-8">
  <title>Résolution Finale des 33 Mots — Q-Vector</title>
  <style>
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: #0F172A; color: #F8FAFC; padding: 24px; }}
    header {{ position: sticky; top: 0; z-index: 1000; background: #1E293B; padding: 16px 24px; border-radius: 12px; margin-bottom: 24px; box-shadow: 0 10px 30px rgba(0,0,0,0.5); border: 1px solid #334155; }}
    h1 {{ font-size: 18px; font-weight: 700; margin-bottom: 6px; }}
    .sub {{ font-size: 13px; color: #94A3B8; }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: 14px; }}
    .card {{ background: #FFFFFF; border-radius: 8px; overflow: hidden; display: flex; flex-direction: column; height: 180px; border: 2px solid #E2E8F0; }}
    .card-header {{ background: #F8FAFC; padding: 8px 10px; display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid #E2E8F0; font-size: 11px; }}
    .card-id {{ font-family: monospace; font-weight: bold; color: #64748B; }}
    .card-text {{ font-size: 15px; font-family: 'Amiri', 'Traditional Arabic', serif; color: #0F172A; font-weight: bold; }}
    .badge {{ background: #E0F2FE; color: #0284C7; padding: 2px 6px; border-radius: 4px; font-size: 10px; font-weight: bold; }}
    .card-body {{ flex: 1; padding: 6px; display: flex; align-items: center; justify-content: center; }}
    svg {{ width: 100%; height: 100%; }}
  </style>
</head>
<body>
  <header>
    <h1>GALERIE DES 33 DERNIERS MOTS CORRIGÉS (ANCRAGE TERMINAL STRICT)</h1>
    <div class="sub">
      Les Alifs de droite sont immunisés, les Damma/Iqlāb restent noirs, et les Waqfs de gauche sont en rouge.
    </div>
  </header>
  <div class="grid">
    {''.join(cards_html)}
  </div>
</body>
</html>
"""

    with open(OUTPUT_HTML, "w", encoding="utf-8") as f:
        f.write(html_content)

    print(f"✔ Galerie des 33 mots finaux générée dans : {OUTPUT_HTML}")
    os.startfile(OUTPUT_HTML)

if __name__ == "__main__":
    main()