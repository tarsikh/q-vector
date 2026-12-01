"""
generate_waqf_curation_tool.py - Outil de Curation Visuelle des 2 939 Waqfs
Interface interactive en 2 couleurs :
- Clique sur une carte pour la marquer en ROUGE (Rejetée).
- Sauvegarde en temps réel dans le navigateur (localStorage).
- Bouton d'export JSON des rejets pour le Script 2.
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
OUTPUT_HTML = os.path.join(SCRIPT_DIR, "waqf_curation_tool.html")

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

def separate_waqf_heuristic(all_contours, waqf_char):
    if len(all_contours) <= 1:
        return all_contours, []

    bboxes = [get_contour_bbox(c) for c in all_contours]
    word_x_min = min(b[0] for b in bboxes)
    word_x_max = max(b[2] for b in bboxes)
    word_w = word_x_max - word_x_min

    left_zone_limit = word_x_min + (0.58 * word_w if word_w > 1200.0 else word_w)

    waqf_indices = set()

    if waqf_char == 'ۚ': # Jīm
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
                        waqf_indices.add(i)
                        break

    elif waqf_char == 'ۖ': # Ṣalē
        sale_cand = [i for i, b in enumerate(bboxes) if (b[2]-b[0]) >= 400.0 and (b[3]-b[1]) >= 280.0 and b[1] >= 700.0 and ((b[0]+b[2])/2) <= left_zone_limit]
        if sale_cand:
            sale_cand.sort(key=lambda i: bboxes[i][3], reverse=True)
            s_idx = sale_cand[0]
            waqf_indices.add(s_idx)
            sx1, sy1, sx2, sy2 = bboxes[s_idx]
            for i, b in enumerate(bboxes):
                if i == s_idx: continue
                cx = (b[0]+b[2])/2.0; cy = (b[1]+b[3])/2.0
                if (sx1 <= cx <= sx2) and (sy1 <= cy <= sy2):
                    waqf_indices.add(i)

    elif waqf_char == 'ۗ': # Qalē
        qale_cand = [i for i, b in enumerate(bboxes) if (b[2]-b[0]) >= 400.0 and (b[3]-b[1]) >= 400.0 and b[1] >= 800.0 and ((b[0]+b[2])/2) <= left_zone_limit]
        if qale_cand:
            qale_cand.sort(key=lambda i: bboxes[i][3], reverse=True)
            q_idx = qale_cand[0]
            waqf_indices.add(q_idx)
            qx1, qy1, qx2, qy2 = bboxes[q_idx]
            bcx = (qx1 + qx2) / 2.0
            for i, b in enumerate(bboxes):
                if i == q_idx: continue
                if (b[2]-b[0]) <= 350.0 and (b[3]-b[1]) <= 350.0 and b[1] >= qy2 - 320.0:
                    if abs((b[0]+b[2])/2.0 - bcx) <= 450.0:
                        waqf_indices.add(i)

    elif waqf_char == 'ۛ': # Mu'ānaqah (3 pts)
        dot_cand = [i for i, b in enumerate(bboxes) if (b[2]-b[0]) <= 320.0 and (b[3]-b[1]) <= 320.0 and b[1] >= 900.0 and ((b[0]+b[2])/2) <= left_zone_limit]
        if len(dot_cand) >= 3:
            dot_cand.sort(key=lambda i: bboxes[i][3], reverse=True)
            top_cx = (bboxes[dot_cand[0]][0] + bboxes[dot_cand[0]][2]) / 2.0
            for i in dot_cand:
                if len(waqf_indices) >= 3: break
                cx = (bboxes[i][0] + bboxes[i][2]) / 2.0
                if abs(cx - top_cx) <= 450.0:
                    waqf_indices.add(i)

    elif waqf_char == 'ۘ': # Mīm
        mim_cand = [i for i, b in enumerate(bboxes) if (b[2]-b[0]) <= 550.0 and (b[3]-b[1]) <= 550.0 and b[1] >= 850.0 and ((b[0]+b[2])/2) <= left_zone_limit]
        if mim_cand:
            mim_cand.sort(key=lambda i: bboxes[i][3], reverse=True)
            waqf_indices.add(mim_cand[0])

    if not waqf_indices:
        # Fallback de secours
        top_i = max(range(len(all_contours)), key=lambda i: bboxes[i][3])
        waqf_indices.add(top_i)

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
    t0 = time.time()
    print("=" * 85)
    print(" GÉNÉRATION DE L'INTERFACE DE TRI VISUEL INTERACTIVE (CURATION TOOL)")
    print("=" * 85)

    conn = sqlite3.connect(OPT_DB)
    cur = conn.cursor()
    cur.execute("""
        SELECT archetype_id, text_content, optimized_path_commands, advance_width
        FROM archetype_glyphs
        ORDER BY archetype_id ASC;
    """)
    all_glyphs = cur.fetchall()
    conn.close()

    waqf_items = []
    for gid, text, cmds_json, adv_w in all_glyphs:
        if text and re.search(WAQF_REGEX, text):
            match = re.search(WAQF_REGEX, text)
            waqf_char = match.group(0)
            waqf_items.append((gid, text, cmds_json, adv_w, waqf_char))

    total_words = len(waqf_items)
    print(f"-> Génération de l'interface pour {total_words:,} mots...")

    SIGN_NAMES = {
        'ۗ': 'Qalē ۗ',
        'ۚ': 'Jīm ۚ',
        'ۖ': 'Ṣalē ۖ',
        'ۘ': 'Mīm ۘ',
        'ۛ': 'Mu\'ānaqah ۛ',
    }

    cards_html = []
    for idx, (gid, text, cmds_json, adv_w, char) in enumerate(waqf_items):
        all_cmds = json.loads(cmds_json)
        all_contours = split_into_contours(all_cmds)
        base_c, waqf_c = separate_waqf_heuristic(all_contours, char)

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

        sign_name = SIGN_NAMES.get(char, 'Autre')
        n_waqf = len(waqf_c)

        card = f"""
        <div class="card" id="card-{gid}" data-id="{gid}" data-char="{char}" onclick="toggleReject({gid})">
          <div class="card-header">
            <span class="card-id">#{gid}</span>
            <span class="card-text">{text}</span>
            <span class="badge" id="badge-{gid}">{sign_name} ({n_waqf})</span>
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
  <title>Curation Visuelle des {total_words:,} Waqfs — Q-Vector</title>
  <style>
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: #0F172A; color: #F8FAFC; padding: 24px; }}
    
    header {{ position: sticky; top: 0; z-index: 1000; background: #1E293B; padding: 16px 24px; border-radius: 12px; margin-bottom: 24px; box-shadow: 0 10px 30px rgba(0,0,0,0.5); display: flex; flex-direction: column; gap: 14px; border: 1px solid #334155; }}
    .header-top {{ display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 16px; }}
    h1 {{ font-size: 18px; font-weight: 700; }}
    
    .stats-bar {{ display: flex; gap: 20px; font-family: monospace; font-size: 14px; }}
    .stat-total {{ color: #94A3B8; }}
    .stat-valid {{ color: #22C55E; font-weight: bold; }}
    .stat-rejected {{ color: #EF4444; font-weight: bold; font-size: 16px; }}

    .actions-bar {{ display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px; }}
    .filters {{ display: flex; gap: 8px; flex-wrap: wrap; }}
    button {{ background: #334155; color: #F8FAFC; border: 1px solid #475569; padding: 6px 12px; border-radius: 6px; cursor: pointer; font-size: 12px; font-weight: 500; transition: all 0.15s; }}
    button:hover {{ background: #475569; }}
    button.active {{ background: #2563EB; border-color: #3B82F6; color: #FFF; }}
    button.filter-rejected {{ background: #7F1D1D; border-color: #DC2626; color: #FCA5A5; }}
    button.filter-rejected.active {{ background: #DC2626; color: #FFF; }}

    .export-btn {{ background: #16A34A; color: #FFF; border: none; padding: 8px 18px; border-radius: 8px; font-weight: 700; font-size: 14px; cursor: pointer; box-shadow: 0 4px 12px rgba(22,163,74,0.3); transition: background 0.15s; }}
    .export-btn:hover {{ background: #15803D; }}

    .grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(210px, 1fr)); gap: 12px; }}
    
    /* CARTES */
    .card {{ background: #FFFFFF; border-radius: 8px; overflow: hidden; display: flex; flex-direction: column; height: 175px; border: 3px solid transparent; cursor: pointer; user-select: none; transition: transform 0.08s, border-color 0.1s; position: relative; }}
    .card:hover {{ transform: translateY(-2px); }}
    
    /* ÉTAT PAR DÉFAUT (ACCEPTÉ) */
    .card.accepted {{ border-color: #E2E8F0; }}
    .card.accepted .badge {{ background: #F1F5F9; color: #475569; }}

    /* ÉTAT REJETÉ (CLIQUE PAR L'UTILISATEUR) */
    .card.rejected {{ border-color: #DC2626 !important; background: #FEF2F2 !important; box-shadow: 0 0 14px rgba(220, 38, 38, 0.4); }}
    .card.rejected .card-header {{ background: #FEE2E2 !important; border-bottom-color: #FECACA !important; }}
    .card.rejected .badge {{ background: #DC2626 !important; color: #FFFFFF !important; font-weight: bold; }}
    .card.rejected::after {{ content: "REJETÉ ✕"; position: absolute; bottom: 8px; right: 8px; background: #DC2626; color: white; font-size: 10px; font-weight: bold; padding: 2px 6px; border-radius: 4px; pointer-events: none; }}

    .card-header {{ background: #F8FAFC; padding: 6px 10px; display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid #E2E8F0; font-size: 11px; }}
    .card-id {{ font-family: monospace; font-weight: bold; color: #64748B; }}
    .card-text {{ font-size: 14px; font-family: 'Amiri', 'Traditional Arabic', serif; color: #0F172A; font-weight: bold; }}
    .badge {{ padding: 2px 5px; border-radius: 4px; font-size: 10px; }}

    .card-body {{ flex: 1; padding: 6px; display: flex; align-items: center; justify-content: center; }}
    svg {{ width: 100%; height: 100%; pointer-events: none; }}
  </style>
</head>
<body>

  <header>
    <div class="header-top">
      <div>
        <h1>INTERFACE DE TRI VISUEL DES WAQFS ({total_words:,} MOTS)</h1>
        <div style="font-size: 12px; color: #94A3B8; margin-top: 3px;">
          Tout est validé par défaut. <strong>Clique sur une image dès qu'elle a un défaut</strong> pour l'encadrer en rouge (Rejet).
        </div>
      </div>
      <div class="stats-bar">
        <span class="stat-total">Total : {total_words:,}</span>
        <span class="stat-valid" id="lblValid">Validés : {total_words:,}</span>
        <span class="stat-rejected" id="lblRejected">Rejetés : 0</span>
      </div>
      <button class="export-btn" onclick="exportRejectedJSON()">💾 Exporter les Rejets (JSON)</button>
    </div>

    <div class="actions-bar">
      <div class="filters">
        <button class="active" onclick="filterDisplay('all')">Tous ({total_words:,})</button>
        <button class="filter-rejected" onclick="filterDisplay('rejected')">🔴 Rejetés uniquement (<span id="btnRejCount">0</span>)</button>
        <button onclick="filterDisplay('accepted')">🟢 Validés uniquement</button>
        <button onclick="filterChar('ۗ')">Qalē ۗ</button>
        <button onclick="filterChar('ۚ')">Jīm ۚ</button>
        <button onclick="filterChar('ۖ')">Ṣalē ۖ</button>
        <button onclick="filterChar('ۘ')">Mīm ۘ</button>
        <button onclick="filterChar('ۛ')">Mu'ānaqah ۛ</button>
      </div>
      <input type="text" id="txtSearch" placeholder="Chercher ID ou Mot..." oninput="searchCards()" style="background: #334155; border: 1px solid #475569; color: #FFF; padding: 5px 10px; border-radius: 6px; font-size: 12px; width: 180px;">
    </div>
  </header>

  <div class="grid" id="mainGrid">
    {''.join(cards_html)}
  </div>

  <script>
    // Récupération de l'état persistant dans le navigateur (localStorage)
    const STORAGE_KEY = "qvector_waqf_rejected_ids";
    let rejectedIds = new Set(JSON.parse(localStorage.getItem(STORAGE_KEY) || "[]"));

    // Initialisation au chargement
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

    // Bascule Rejeter / Valider au clic direct sur la carte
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
      document.getElementById("btnRejCount").innerText = count;
      document.getElementById("lblValid").innerText = "Validés : " + (total - count);
    }}

    // Filtres
    function filterDisplay(type) {{
      document.querySelectorAll('.filters button').forEach(b => b.classList.remove('active'));
      event.target.classList.add('active');

      document.querySelectorAll('.card').forEach(card => {{
        if (type === 'all') card.style.display = 'flex';
        else if (type === 'rejected') card.style.display = card.classList.contains('rejected') ? 'flex' : 'none';
        else if (type === 'accepted') card.style.display = card.classList.contains('accepted') ? 'flex' : 'none';
      }});
    }}

    function filterChar(char) {{
      document.querySelectorAll('.filters button').forEach(b => b.classList.remove('active'));
      event.target.classList.add('active');

      document.querySelectorAll('.card').forEach(card => {{
        card.style.display = (card.dataset.char === char) ? 'flex' : 'none';
      }});
    }}

    function searchCards() {{
      const q = document.getElementById("txtSearch").value.trim().toLowerCase();
      document.querySelectorAll('.card').forEach(card => {{
        const text = card.innerText.toLowerCase();
        card.style.display = text.includes(q) ? 'flex' : 'none';
      }});
    }}

    // Exportation du fichier JSON pour le Script 2
    function exportRejectedJSON() {{
      const arr = Array.from(rejectedIds).sort((a,b) => a - b);
      const dataStr = "data:text/json;charset=utf-8," + encodeURIComponent(JSON.stringify(arr, null, 2));
      const downloadAnchor = document.createElement('a');
      downloadAnchor.setAttribute("href", dataStr);
      downloadAnchor.setAttribute("download", "waqf_rejected_ids.json");
      document.body.appendChild(downloadAnchor);
      downloadAnchor.click();
      downloadAnchor.remove();
      alert("✅ Fichier 'waqf_rejected_ids.json' téléchargé avec succès (" + arr.length + " mots rejetés) !");
    }}
  </script>

</body>
</html>
"""

    with open(OUTPUT_HTML, "w", encoding="utf-8") as f:
        f.write(html_content)

    total_time = time.time() - t0
    print("-" * 85)
    print(f"✅ INTERFACE DE CURATION GÉNÉRÉE EN {total_time:.2f}s DANS : {OUTPUT_HTML}")
    print(f"   • Total cartes interactives : {total_words:,}")
    print("=" * 85)

    try:
        os.startfile(OUTPUT_HTML)
    except Exception:
        pass

if __name__ == "__main__":
    main()