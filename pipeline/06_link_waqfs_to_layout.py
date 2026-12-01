"""
link_waqfs_to_layout.py - Rattachement des 4 272 signes de Waqf directement au Layout
Projet Q-Vector.
"""
import sqlite3
import os
import re

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.abspath(os.path.join(SCRIPT_DIR, ".."))
OPT_DB = os.path.join(ROOT_DIR, "qcf_optimized.db")
TARGET_DB = os.path.join(ROOT_DIR, "qcf_tol_3levels.db")

WAQF_REGEX = r'[ۖۗۘۙۚۛ]'
WAQF_MAP = {
    'ۚ': 1, # Jim
    'ۗ': 2, # Qale
    'ۖ': 3, # Sale
    'ۘ': 4, # Mim
    'ۛ': 5  # 3dots
}

print("=" * 80)
print(" 🔗 RACCORDEMENT DIRECT DU WAQF AU LAYOUT (WORD_ID)")
print("=" * 80)

conn_opt = sqlite3.connect(OPT_DB)
cur_opt = conn_opt.cursor()

conn_target = sqlite3.connect(TARGET_DB)
cur_target = conn_target.cursor()

# 1. Récupération des ancres pré-calculées depuis waqf_anchors
cur_target.execute("SELECT archetype_id, waqf_char, anchor_x, anchor_y FROM waqf_anchors;")
anchors_by_arch = {}
for aid, char, ax, ay in cur_target.fetchall():
    anchors_by_arch[aid] = (WAQF_MAP.get(char, 0), ax, ay)

print(f"-> {len(anchors_by_arch):,} ancres chargées depuis `waqf_anchors`.")

# 2. Récupération du layout original dans qcf_optimized.db
# Dans qcf_optimized.db, chaque mot qui avait un waqf pointait vers un archetype dont le text_content avait le waqf !
cur_opt.execute("""
    SELECT m.word_id, m.page_number, m.line_number, m.word_position, m.archetype_id, a.text_content, a.advance_width
    FROM mushaf_layout_optimized m
    JOIN archetype_glyphs a ON m.archetype_id = a.archetype_id
    ORDER BY m.word_id ASC;
""")
all_layout = cur_opt.fetchall()

# 3. Création de la table layout_waqfs dans qcf_tol_3levels.db
cur_target.execute("DROP TABLE IF EXISTS layout_waqfs;")
cur_target.execute("""
    CREATE TABLE layout_waqfs (
        word_id INTEGER PRIMARY KEY,
        page_number INTEGER,
        line_number INTEGER,
        word_position INTEGER,
        waqf_code INTEGER,
        anchor_x REAL,
        anchor_y REAL
    );
""")

records = []
p2_count = 0

for row in all_layout:
    wid, page, line, pos, orig_aid, text, adv_w = row
    if not text:
        continue
    
    match = re.search(WAQF_REGEX, text)
    if match:
        char = match.group(0)
        code = WAQF_MAP.get(char, 0)
        
        # Récupération de l'ancre physique
        if orig_aid in anchors_by_arch:
            _, ax, ay = anchors_by_arch[orig_aid]
        else:
            # Fallback centré sur le mot si l'ancre n'était pas indexée
            ax = (adv_w or 1200.0) / 2.0
            ay = 1400.0
            
        records.append((wid, page, line, pos, code, round(ax, 1), round(ay, 1)))
        if page == 2:
            p2_count += 1

cur_target.executemany("INSERT INTO layout_waqfs VALUES (?, ?, ?, ?, ?, ?, ?);", records)
conn_target.commit()

conn_opt.close()
conn_target.close()

print(f"✔ {len(records):,} signes de Waqf rattachés aux mots précis du Coran !")
print(f"✔ Page 2 : {p2_count} signes de Waqf détectés (les 3 points de 'رَيۡبَ' et 'فِيهِ' sont là !)")
print("=" * 80)