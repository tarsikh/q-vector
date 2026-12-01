import sqlite3, json, os

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.abspath(os.path.join(SCRIPT_DIR, ".."))
DB_OPT = os.path.join(ROOT_DIR, "qcf_optimized.db")
DB_3L = os.path.join(ROOT_DIR, "qcf_tol_3levels.db")

c3 = sqlite3.connect(DB_3L).cursor()
copt = sqlite3.connect(DB_OPT).cursor()

# 1. Vérification visuelle des 8 archétypes Saktah (ۜ) dans qcf_tol_3levels.db
saktahs = c3.execute("""
    SELECT archetype_id, text_content, num_points, optimized_path_commands
    FROM archetype_glyphs WHERE text_content LIKE '%ۜ%';
""").fetchall()
print(f"=== 1. ARCHÉTYPES SAKTAH (ۜ) DANS LA BASE FINALE : {len(saktahs)} ===")
svg_cards = []
for gid, txt, pts, pj in saktahs:
    cmds = json.loads(pj)
    xs = [c[1] for c in cmds if c[0] in ("M","L","Q")] + [c[3] for c in cmds if c[0]=="Q"]
    ys = [c[2] for c in cmds if c[0] in ("M","L","Q")] + [c[4] for c in cmds if c[0]=="Q"]
    d = " ".join(
        f"{c[0]} {c[1]} {c[2]}" if c[0] in ("M","L") else (f"Q {c[1]} {c[2]} {c[3]} {c[4]}" if c[0]=="Q" else "Z")
        for c in cmds
    )
    print(f"  • Arch #{gid} | '{txt}' | {pts} pts")
    vb = f"{min(xs)-150} {-max(ys)-150} {(max(xs)-min(xs))+300} {(max(ys)-min(ys))+300}"
    svg_cards.append(f'<div style="border:1px solid #334155;padding:12px;border-radius:8px;background:#fff;color:#111;text-align:center;"><div>#{gid} ({pts} pts)</div><svg style="height:120px;" viewBox="{vb}"><g transform="scale(1,-1)"><path d="{d}" fill="#111" fill-rule="evenodd"/></g></svg></div>')

with open(os.path.join(SCRIPT_DIR, "check_saktah.html"), "w", encoding="utf-8") as f:
    f.write(f'<body style="background:#0f172a;display:grid;grid-template-columns:repeat(4,1fr);gap:16px;padding:20px;font-family:sans-serif;">{"".join(svg_cards)}</body>')

# 2. Audit hauteur : vérifier si des mots de hauteurs très différentes (>25%) ont été fusionnés en Phase 3-levels (risque Lā soudé)
opt_h = {r[0]: (r[1], r[2]) for r in copt.execute("SELECT archetype_id, text_content, bbox_height FROM archetype_glyphs;").fetchall()}
cur_h = {r[0]: r[1] for r in c3.execute("SELECT archetype_id, bbox_height FROM archetype_glyphs;").fetchall()}

# Comparer chaque mot du layout entre qcf_optimized et qcf_tol_3levels
m_opt = copt.execute("SELECT word_id, archetype_id FROM mushaf_layout_optimized;").fetchall()
m_3l = dict(c3.execute("SELECT word_id, archetype_id FROM mushaf_layout_optimized;").fetchall())

height_diffs = []
for wid, aid_opt in m_opt:
    aid_3 = m_3l.get(wid)
    if aid_3 and aid_opt != aid_3 and aid_opt in opt_h and aid_3 in cur_h:
        txt, h_opt = opt_h[aid_opt]
        h_3 = cur_h[aid_3]
        if abs(h_opt - h_3) > 350.0 and not any(w in (txt or "") for w in "ۖۗۘۙۚۛ"):
            height_diffs.append((wid, txt, round(h_opt), round(h_3), aid_opt, aid_3))

print(f"\n=== 2. FUSIONS AVEC ÉCART DE HAUTEUR > 350 UPM (Hors 5 Waqfs) : {len(height_diffs)} ===")
for row in height_diffs[:15]:
    print(f"  • word_id={row[0]} | '{row[1]}' | H_orig={row[2]} -> H_canon={row[3]} (Arch {row[4]} -> {row[5]})")
print("✔ Aperçu visuel généré : check_saktah.html")