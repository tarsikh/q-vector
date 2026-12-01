"""
fix_advance_width.py - Réinjection de la largeur typographique (advance_width)
Répare l'omission de la Phase 2 pour restaurer la justification exacte de Médine.
Projet Q-Vector.
"""

import sqlite3
import os
import time

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.abspath(os.path.join(SCRIPT_DIR, "..", ".."))
OPT_DB_PATH = os.path.join(ROOT_DIR, "qcf_optimized.db")
RAW_DB_PATH = os.path.join(ROOT_DIR, "qcf_raw_extracted.db")

def main():
    t0 = time.time()
    print("=" * 80)
    print(" RÉINJECTION DE ADVANCE_WIDTH DANS ARCHETYPE_GLYPHS")
    print("=" * 80)

    if not os.path.exists(OPT_DB_PATH):
        print(f"❌ Erreur : Fichier introuvable : {OPT_DB_PATH}")
        return
    if not os.path.exists(RAW_DB_PATH):
        print(f"❌ Erreur : Fichier introuvable : {RAW_DB_PATH}")
        return

    conn = sqlite3.connect(OPT_DB_PATH)
    cur = conn.cursor()
    cur.execute("PRAGMA journal_mode = WAL;")
    cur.execute("PRAGMA synchronous = OFF;")

    # 1. Ajout de la colonne advance_width si elle n'existe pas encore
    print("-> [1/4] Vérification du schéma de archetype_glyphs...")
    cur.execute("PRAGMA table_info(archetype_glyphs);")
    columns = [col[1] for col in cur.fetchall()]
    
    if "advance_width" not in columns:
        print("   • Ajout de la colonne 'advance_width' (REAL)...")
        cur.execute("ALTER TABLE archetype_glyphs ADD COLUMN advance_width REAL DEFAULT 0.0;")
        conn.commit()
    else:
        print("   • La colonne 'advance_width' existe déjà.")

    # 2. Attachement de la base source brute
    print("-> [2/4] Connexion à qcf_raw_extracted.db...")
    cur.execute(f"ATTACH DATABASE '{RAW_DB_PATH}' AS raw_db;")

    # 3. Mise à jour en bloc via source_glyph_uid
    print("-> [3/4] Transfert des largeurs d'avance réelles depuis raw_glyphs...")
    cur.execute("""
        UPDATE archetype_glyphs
        SET advance_width = (
            SELECT raw_db.raw_glyphs.advance_width
            FROM raw_db.raw_glyphs
            WHERE raw_db.raw_glyphs.glyph_uid = archetype_glyphs.source_glyph_uid
        );
    """)
    conn.commit()
    print(f"   • Lignes mises à jour : {cur.rowcount:,}")

    # 4. Audit et validation
    print("-> [4/4] Audit de contrôle...")
    cur.execute("SELECT COUNT(*) FROM archetype_glyphs WHERE advance_width IS NULL OR advance_width <= 0;")
    zeros_count = cur.fetchone()[0]

    cur.execute("SELECT MIN(advance_width), AVG(advance_width), MAX(advance_width) FROM archetype_glyphs;")
    min_w, avg_w, max_w = cur.fetchone()

    cur.execute("DETACH DATABASE raw_db;")
    conn.close()

    print("-" * 80)
    print(f"✅ OPÉRATION RÉUSSIE EN {time.time() - t0:.2f} SECONDES !")
    print(f"   • Glyphes sans largeur valide : {zeros_count}")
    print(f"   • Largeur Min / Moyenne / Max : {min_w:.1f} / {avg_w:.1f} / {max_w:.1f} UPM")
    print("=" * 80)

if __name__ == "__main__":
    main()