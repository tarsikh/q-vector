import sqlite3, json, os, re

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.abspath(os.path.join(SCRIPT_DIR, ".."))
DB_OPT = os.path.join(ROOT_DIR, "qcf_optimized.db")
DB_3L = os.path.join(ROOT_DIR, "qcf_tol_3levels.db")

copt = sqlite3.connect(DB_OPT).cursor()
c3 = sqlite3.connect(DB_3L).cursor()

def strip_tashkeel(s):
    return re.sub(r'[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED]', '', s or '')

# Vrais emplacements du signe Lā (ۙ) dans le Mushaf de Médine (Hafs) :
TARGETS = [
    (2, 25, "رزق"),       # رِّزۡقٗاۙ قَالُواْ
    (5, 4, "الطيب"),      # ٱلطَّيِّبَٰتُۙ وَمَا
    (5, 106, "قرب"),      # قُرۡبَىٰۙ وَلَا
    (16, 32, "طيبين"),    # طَيِّبِينَۙ يَقُولُونَ
]

def to_svg(cmds_json):
    cmds = json.loads(cmds_json)
    xs = [c[1] for c in cmds if c[0] in ("M","L","Q")] + [c[3] for c in cmds if c[0]=="Q"]
    ys = [c[2] for c in cmds if c[0] in ("M","L","Q")] + [c[4] for c in cmds if c[0]=="Q"]
    d = " ".join(
        f"{c[0]} {c[1]} {c[2]}" if c[0] in ("M","L") else (f"Q {c[1]} {c[2]} {c[3]} {c[4]}" if c[0]=="Q" else "Z")
        for c in cmds
    )
    vb = f"{min(xs)-150} {-max(ys)-150} {(max(xs)-min(xs))+300} {(max(ys)-min(ys))+300}"
    return f'<svg style="height:120px;" viewBox="{vb}"><g transform="scale(1,-1)"><path d="{d}" fill="#111" fill-rule="evenodd"/></g></svg>'

cards = []
for s, v, root in TARGETS:
    rows_opt = copt.execute("""
        SELECT m.word_id, m.archetype_id, a.text_content, a.bbox_height, a.optimized_path_commands
        FROM mushaf_layout_optimized m JOIN archetype_glyphs a ON m.archetype_id = a.archetype_id
        WHERE m.surah_number=? AND m.verse_number=?;
    """, (s, v)).fetchall()

    for wid, aid_opt, txt, h_opt, pj_opt in rows_opt:
        clean = strip_tashkeel(txt).replace('ٱ', 'ا').replace('ٰ', '')
        if root not in clean:
            continue
        row_3 = c3.execute("""
            SELECT m.archetype_id, a.bbox_height, a.optimized_path_commands
            FROM mushaf_layout_optimized m JOIN archetype_glyphs a ON m.archetype_id = a.archetype_id
            WHERE m.word_id=?;
        """, (wid,)).fetchone()
        aid_3, h_3, pj_3 = row_3
        status = "IDENTIQUE" if aid_opt == aid_3 else f"FUSIONNÉ ({aid_opt} -> {aid_3})"
        print(f"Verset {s}:{v} | '{txt}' | {status} | H: {round(h_opt)} -> {round(h_3)}")
        cards.append(f'''
        <div style="background:#1e293b;padding:14px;border-radius:10px;border:1px solid #334155;">
            <div style="color:#38bdf8;font-weight:bold;margin-bottom:8px;">Verset {s}:{v} — {txt} ({status})</div>
            <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px;text-align:center;">
                <div style="background:#fff;padding:8px;border-radius:6px;color:#111;">
                    <div style="font-size:11px;color:#64748b;">qcf_optimized (Avant 3-niv)</div>
                    {to_svg(pj_opt)}
                </div>
                <div style="background:#fff;padding:8px;border-radius:6px;color:#111;">
                    <div style="font-size:11px;color:#64748b;">qcf_tol_3levels (Actuel)</div>
                    {to_svg(pj_3)}
                </div>
            </div>
        </div>''')

with open(os.path.join(SCRIPT_DIR, "check_la.html"), "w", encoding="utf-8") as f:
    f.write(f'<body style="background:#0f172a;display:grid;grid-template-columns:1fr 1fr;gap:16px;padding:20px;font-family:sans-serif;">{"".join(cards)}</body>')
print("✔ Aperçu généré : check_la.html")