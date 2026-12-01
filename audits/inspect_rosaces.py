"""
inspect_rosaces.py - Diagnostic des médaillons de versets dans qcf_tol_3levels.db
"""

import os
import sqlite3

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.abspath(os.path.join(SCRIPT_DIR, ".."))
DB_PATH = os.path.join(ROOT_DIR, "qcf_tol_3levels.db")

conn = sqlite3.connect(DB_PATH)
cur = conn.cursor()

print("=" * 80)
print(" 🔬 DIAGNOSTIC DES MÉDAILLONS DE VERSETS (ROSACES)")
print("=" * 80)

# 1. Combien d'archétypes sont des fins de versets ?
cur.execute("""
    SELECT COUNT(*), SUM(num_points), AVG(num_points)
    FROM archetype_glyphs
    WHERE text_content LIKE 'V%' OR text_content LIKE 'v%';
""")
count_v, total_pts_v, avg_pts_v = cur.fetchone()

# 2. Total général de la base pour comparaison
cur.execute("SELECT COUNT(*), SUM(num_points) FROM archetype_glyphs;")
total_all, total_pts_all = cur.fetchone()

# 3. Occurrences dans le layout (combien de fois ils sont appelés)
cur.execute("""
    SELECT COUNT(*)
    FROM mushaf_layout_optimized m
    JOIN archetype_glyphs a ON m.archetype_id = a.archetype_id
    WHERE a.text_content LIKE 'V%' OR a.text_content LIKE 'v%';
""")
layout_calls = cur.fetchone()[0]

conn.close()

pct_pts = (total_pts_v / total_pts_all) * 100.0 if total_pts_all else 0.0

print(f"  • Archétypes de rosaces identifiés  : {count_v:,} formes")
print(
    f"  • Points Bézier consommés           : {total_pts_v:,} points ({pct_pts:.1f}% de TOUTE la base !)"
)
print(f"  • Moyenne par rosace                : {avg_pts_v:.1f} points")
print(f"  • Nombre d'appels dans les 604 pages: {layout_calls:,} fois")
print("-" * 80)
print(
    f"  🎯 OBJECTIF : Remplacer ces {count_v:,} formes par 1 SEULE rosace + 10 chiffres."
)
print(f"  📉 GAIN IMMÉDIAT VISÉ : ~ {total_pts_v - 250:,} points éliminés !")
print("=" * 80)