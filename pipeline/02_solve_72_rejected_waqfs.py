"""
review_72_v4_interactive.py - Curation interactive des 72 mots avec l'algorithme V4
Applique le code V4 d'origine strictement sur les 72 IDs.
Permet de cliquer sur les quelques erreurs restantes et d'exporter le JSON final.
Projet Q-Vector.
"""

import sqlite3
import json
import os
import re
import time

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.abspath(os.path.join(SCRIPT_DIR, ".."))
OPT_DB = os.path.join(ROOT_DIR, "qcf_optimized.db")
OUTPUT_HTML = os.path.join(SCRIPT_DIR, "review_72_v4.html")

# Tes 72 IDs rejetés du tour 1
REJECTED_IDS = [
    98, 99, 928, 974, 975, 1846, 2484, 3047, 3113, 4012, 4613, 5025, 5117,
    5350, 5394, 5941, 6278, 6797, 7573, 7909, 8987, 9320, 9321, 9336, 9405,
    9877, 9904, 9981, 10051, 10380, 10568, 10700, 11406, 11432, 11791, 12737,
    12933, 14481, 14524, 14653, 14981, 14998, 16410, 16659, 17000, 17642,
    18267, 19178, 19202, 19964, 20173, 20638, 20728, 20801, 21344, 21460,
    21676, 21732, 21755, 21795, 22374, 22532, 22824, 23585, 24224, 24245,
    24788, 24852, 25061, 25195, 25800, 26143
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

def separate_waqf_typed(all_contours, waqf_char):
    """L'algorithme V4 exact que tu as partagé."""
    if len(all_contours) <= 1:
        return all_contours, []

    bboxes = [get_contour_bbox(c) for c in all_contours]
    word_x_min = min(b[0] for b in bboxes)
    word_x_max = max(b[2] for b in bboxes)
    word_w = word_x_max - word_x_min

    right_limit_x = word_x_min + (0.68 * word_w if word_w > 1200.0 else word_w)

    eligible_indices = []
    for idx, (x1, y1, x2, y2) in enumerate(bboxes):
        w = x2 - x1
        h = y2 - y1
        cx = (x1 + x2) / 2.0
        aspect = w / max(h, 1.0)

        if aspect > 1.85 and w > 500.0:
            continue
        if y1 < 1100.0:
            continue
        if cx > right_limit_x:
            continue
        if w < 1250.0 and h < 1150.0:
            eligible_indices.append((idx, y2, y1, cx))

    if not eligible_indices:
        return all_contours, []

    eligible_indices.sort(key=lambda item: item[1], reverse=True)
    top_idx = eligible_indices[0][0]
    top_y_max = eligible_indices[0][1]
    top_cx = eligible_indices[0][3]

    if waqf_char == 'ۛ':
        max_allowed = 3
        span_y = 700.0
    elif waqf_char == 'ۘ':
        max_allowed = 2
        span_y = 580.0
    elif waqf_char == 'ۗ':
        max_allowed = 3
        span_y = 1000.0
    elif waqf_char in ('ۚ', 'ۖ'):
        max_allowed = 2
        span_y = 950.0
    else:
        max_allowed = 2
        span_y = 750.0

    altitude_floor = top_y_max - span_y

    waqf_candidates = []
    for idx, y2, y1, cx in eligible_indices:
        if y2 >= altitude_floor and abs(cx - top_cx) < 650.0:
            waqf_candidates.append(idx)

    waqf_indices = set(waqf_candidates[:max_allowed])
    waqf_indices.add(top_idx)

    base_contours = [c for idx, c in enumerate(all_contours) if idx not in waqf_indices]
    waqf_contours = [c for idx, c in enumerate(all_contours) if idx in waqf_indices]

    return base_contours, waqf_contours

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
    t0 = time.time()
    print("=" * 85)
    print(f" INTERFACE DE REVIEW INTERACTIVE DES {len(REJECTED_IDS)} MOTS (ALGORITHME V4)")
    print("=" * 85)

    conn = sqlite3.connect(OPT_DB)
    cur = conn.cursor()
    cur.execute("""
        SELECT archetype_id, text_content, optimized_path_commands, advance_width
        FROM archetype_glyphs
        WHERE archetype_id IN ({})
        ORDER BY archetype_id ASC;
    """.format(",".join(map(str, REJECTED_IDS))))
    glyphs = cur.fetchall()
    conn.close()

    cards_html = []
    for gid, text, cmds_json, adv_w in glyphs:
        all_cmds = json.loads(cmds_json)
        all_contours = split_into_contours(all_cmds)

        match = re.search(WAQF_REGEX, text)
        waqf_char = match.group(0) if match else 'ۚ'

        base_c, waqf_c = separate_waqf_typed(all_contours, waqf_char)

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
        <div class="card accepted" id="card-{gid}" data-id="{gid}" onclick="toggleReject({gid})">
          <div class="card-header">
            <span class="card-id">#{gid}</span>
            <span class="card-text">{text}</span>
            <span class="badge" id="badge-{gid}">{n_waqf} contours</span>
          </div>
          <div class="card-body">
            <svg viewBox="{vb_x:.1f} {vb_y:.1f} {vb_w:.1f} {vb_h:.1f}" width="100%" height="100%">
              <g transform="scale(1, -1)">
                <!-- MOT EN NOIR -->
                <path d="{d_base}" fill="#0F172A" />
                <!-- WAQF EN ROUGE -->
                <path d="{d_waqf}" fill="#DC2626" />
              </g>
            </svg>
          </div>
        </div>
        """
        cards_html.append(card)

    total_words = len(glyphs)
    html_content = f"""<!DOCTYPE html>
<html lang="fr">
<head>
  <meta charset="UTF-8">
  <title>Tri des 72 Mots (V4) — Q-Vector</title>
  <style>
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: #0F172A; color: #F8FAFC; padding: 24px; }}
    
    header {{ position: sticky; top: 0; z-index: 1000; background: #1E293B; padding: 16px 24px; border-radius: 12px; margin-bottom: 24px; box-shadow: 0 10px 30px rgba(0,0,0,0.5); display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 16px; border: 1px solid #334155; }}
    h1 {{ font-size: 18px; font-weight: 700; }}
    
    .stats-bar {{ display: flex; gap: 20px; font-family: monospace; font-size: 14px; }}
    .stat-total {{ color: #94A3B8; }}
    .stat-valid {{ color: #22C55E; font-weight: bold; }}
    .stat-rejected {{ color: #EF4444; font-weight: bold; font-size: 16px; }}

    .export-btn {{ background: #16A34A; color: #FFF; border: none; padding: 8px 18px; border-radius: 8px; font-weight: 700; font-size: 14px; cursor: pointer; box-shadow: 0 4px 12px rgba(22,163,74,0.3); transition: background 0.15s; }}
    .export-btn:hover {{ background: #15803D; }}

    .grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: 14px; }}
    
    .card {{ background: #FFFFFF; border-radius: 8px; overflow: hidden; display: flex; flex-direction: column; height: 180px; border: 3px solid transparent; cursor: pointer; user-select: none; transition: transform 0.08s, border-color 0.1s; position: relative; }}
    .card:hover {{ transform: translateY(-2px); }}
    
    .card.accepted {{ border-color: #E2E8F0; }}
    .card.accepted .badge {{ background: #F1F5F9; color: #475569; }}

    .card.rejected {{ border-color: #DC2626 !important; background: #FEF2F2 !important; box-shadow: 0 0 14px rgba(220, 38, 38, 0.4); }}
    .card.rejected .card-header {{ background: #FEE2E2 !important; border-bottom-color: #FECACA !important; }}
    .card.rejected .badge {{ background: #DC2626 !important; color: #FFFFFF !important; font-weight: bold; }}
    .card.rejected::after {{ content: "REJETÉ ✕"; position: absolute; bottom: 8px; right: 8px; background: #DC2626; color: white; font-size: 10px; font-weight: bold; padding: 2px 6px; border-radius: 4px; pointer-events: none; }}

    .card-header {{ background: #F8FAFC; padding: 6px 10px; display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid #E2E8F0; font-size: 11px; }}
    .card-id {{ font-family: monospace; font-weight: bold; color: #64748B; }}
    .card-text {{ font-size: 15px; font-family: 'Amiri', 'Traditional Arabic', serif; color: #0F172A; font-weight: bold; }}
    .badge {{ padding: 2px 6px; border-radius: 4px; font-size: 10px; }}

    .card-body {{ flex: 1; padding: 6px; display: flex; align-items: center; justify-content: center; }}
    svg {{ width: 100%; height: 100%; pointer-events: none; }}
  </style>
</head>
<body>

  <header>
    <div>
      <h1>TRI DES {total_words} MOTS CIBLÉS (ALGORITHME V4)</h1>
      <div style="font-size: 12px; color: #94A3B8; margin-top: 3px;">
        Clique sur les cartes qui ont encore un défaut pour les marquer en rouge, puis exporte le JSON final.
      </div>
    </div>
    <div class="stats-bar">
      <span class="stat-total">Total : {total_words}</span>
      <span class="stat-valid" id="lblValid">Validés : {total_words}</span>
      <span class="stat-rejected" id="lblRejected">Rejetés : 0</span>
    </div>
    <button class="export-btn" onclick="exportRejectedJSON()">💾 Exporter les rejets restants (JSON)</button>
  </header>

  <div class="grid" id="mainGrid">
    {''.join(cards_html)}
  </div>

  <script>
    const STORAGE_KEY = "qvector_72_v4_rejected";
    let rejectedIds = new Set(JSON.parse(localStorage.getItem(STORAGE_KEY) || "[]"));

    document.addEventListener("DOMContentLoaded", () => {{
      document.querySelectorAll('.card').forEach(card => {{
        const id = parseInt(card.dataset.id, 10);
        if (rejectedIds.has(id)) {{
          card.classList.add('rejected');
          card.classList.remove('accepted');
        }} else {{
          card.classList.add('accepted');
          card.classList.remove('rejected');
        }}
      }});
      updateCounts();
    }});

    function toggleReject(id) {{
      const card = document.getElementById("card-" + id);
      if (rejectedIds.has(id)) {{
        rejectedIds.delete(id);
        card.classList.remove('rejected');
        card.classList.add('accepted');
      }} else {{
        rejectedIds.add(id);
        card.classList.add('rejected');
        card.classList.remove('accepted');
      }}
      localStorage.setItem(STORAGE_KEY, JSON.stringify(Array.from(rejectedIds)));
      updateCounts();
    }}

    function updateCounts() {{
      const count = rejectedIds.size;
      const total = {total_words};
      document.getElementById("lblRejected").innerText = "Rejetés : " + count;
      document.getElementById("lblValid").innerText = "Validés : " + (total - count);
    }}

    function exportRejectedJSON() {{
      const arr = Array.from(rejectedIds).sort((a,b) => a - b);
      const dataStr = "data:text/json;charset=utf-8," + encodeURIComponent(JSON.stringify(arr, null, 2));
      const downloadAnchor = document.createElement('a');
      downloadAnchor.setAttribute("href", dataStr);
      downloadAnchor.setAttribute("download", "waqf_rejected_round2.json");
      document.body.appendChild(downloadAnchor);
      downloadAnchor.click();
      downloadAnchor.remove();
      alert("✅ Fichier 'waqf_rejected_round2.json' exporté avec succès (" + arr.length + " mots récalcitrants) !");
    }}
  </script>

</body>
</html>
"""

    with open(OUTPUT_HTML, "w", encoding="utf-8") as f:
        f.write(html_content)

    print(f"✔ Interface des 72 mots générée dans : {OUTPUT_HTML}")
    os.startfile(OUTPUT_HTML)

if __name__ == "__main__":
    main()