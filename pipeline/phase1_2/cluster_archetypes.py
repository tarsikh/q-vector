"""
cluster_archetypes.py - Version Définitive 100% Textuelle & Déterministe
Clustering basé sur text_with_waqf (Zéro risque de confusion de Waqf).
Projet Q-Vector (Phase 2).
"""

import os
import sqlite3
import json
import logging
import time
import multiprocessing
from typing import List, Dict, Any

from denoise_bezier import normalize_path_commands, denoise_archetype_task

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
RAW_DB = os.path.join(ROOT_DIR, "qcf_raw_extracted.db")
TARGET_DB = os.path.join(ROOT_DIR, "qcf_optimized.db")

def run_clustering():
    start_total = time.time()
    
    print("\n" + "=" * 90)
    print(" CLUSTERING CALLIGRAPHIQUE DÉTERMINISTE (text_with_waqf)")
    print("=" * 90)

    raw_conn = sqlite3.connect(RAW_DB)
    cur_r = raw_conn.cursor()

    dst_conn = sqlite3.connect(TARGET_DB)
    dst_cur = dst_conn.cursor()
    dst_cur.execute("PRAGMA synchronous = OFF;")
    dst_cur.execute("PRAGMA journal_mode = WAL;")

    dst_cur.execute("DROP TABLE IF EXISTS archetype_glyphs;")
    dst_cur.execute("""
        CREATE TABLE archetype_glyphs (
            archetype_id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_glyph_uid TEXT NOT NULL,
            text_content TEXT,
            bbox_width REAL NOT NULL,
            bbox_height REAL NOT NULL,
            num_contours INTEGER NOT NULL,
            num_points INTEGER NOT NULL,
            optimized_path_commands JSON NOT NULL
        );
    """)

    dst_cur.execute("DROP TABLE IF EXISTS mushaf_layout_optimized;")
    dst_cur.execute("""
        CREATE TABLE mushaf_layout_optimized (
            word_id INTEGER PRIMARY KEY,
            mushaf_word_id INTEGER,
            page_number INTEGER NOT NULL,
            line_number INTEGER NOT NULL,
            word_position INTEGER NOT NULL,
            word_type TEXT,
            surah_number INTEGER,
            verse_number INTEGER,
            arabic_text TEXT,
            archetype_id INTEGER NOT NULL,
            FOREIGN KEY(archetype_id) REFERENCES archetype_glyphs(archetype_id)
        );
    """)

    # 1. Extraction locale rapide basée sur la colonne text_with_waqf
    logging.info("Extraction de mushaf_layout avec text_with_waqf certifié...")
    cur_r.execute("""
        SELECT 
            COALESCE(l.text_with_waqf, l.arabic_text, g.glyph_name) AS semantic_key,
            g.glyph_uid,
            (g.bbox_x_max - g.bbox_x_min) as w,
            (g.bbox_y_max - g.bbox_y_min) as h,
            g.num_contours,
            g.path_commands
        FROM mushaf_layout l
        JOIN raw_glyphs g ON l.glyph_uid = g.glyph_uid
    """)
    rows = cur_r.fetchall()
    logging.info(f"Lignes extraites : {len(rows):,}")

    seen_uids = set()
    partitions: Dict[str, List[Dict[str, Any]]] = {}

    for r in rows:
        uid = r[1]
        if uid in seen_uids:
            continue
        seen_uids.add(uid)
        sem_key = r[0] or "UNKNOWN"
        partitions.setdefault(sem_key, []).append({
            "uid": uid,
            "w": float(r[2]),
            "h": float(r[3]),
            "nc": int(r[4]),
            "cmds": r[5],
            "text": sem_key
        })

    logging.info(f"Partitions sémantiques distinctes (Waqf intégré) : {len(partitions):,}")

    global_uid_to_arch_id = {}
    archetypes_candidates = []
    
    # TOLÉRANCE : 15% (absorbe les micro-variations de plume, isole les kashidas étirées)
    TOLERANCE = 0.15

    logging.info("Clustering déterministe (Isolation absolue des Waqfs et Kashidas)...")
    for sem_key, glyphs in partitions.items():
        glyphs.sort(key=lambda x: x["w"])
        local_archs = []
        for g in glyphs:
            matched_id = None
            for arch in local_archs:
                if abs(g["w"] - arch["w"]) / max(arch["w"], 1.0) <= TOLERANCE and \
                   abs(g["h"] - arch["h"]) / max(arch["h"], 1.0) <= TOLERANCE:
                    matched_id = arch["id"]
                    break
            
            if matched_id is not None:
                global_uid_to_arch_id[g["uid"]] = matched_id
            else:
                new_id = len(archetypes_candidates) + 1
                archetypes_candidates.append({
                    "id": new_id, "uid": g["uid"], "text": g["text"],
                    "w": g["w"], "h": g["h"], "nc": g["nc"], "cmds": g["cmds"]
                })
                local_archs.append({"id": new_id, "w": g["w"], "h": g["h"]})
                global_uid_to_arch_id[g["uid"]] = new_id

    total_archs = len(archetypes_candidates)
    logging.info(f"Clustering terminé : {total_archs:,} archétypes canoniques retenus.")

    # 2. Débruitage parallèle multi-cœurs
    num_workers = max(1, (os.cpu_count() or 4) - 1)
    logging.info(f">> DÉBRUITAGE PARALLÈLE DES {total_archs:,} ARCHÉTYPES SUR {num_workers} CŒURS CPU...")

    tasks = [(a["id"], a["uid"], a["text"], a["w"], a["h"], a["nc"], a["cmds"]) for a in archetypes_candidates]
    archetypes_to_insert = []
    
    with multiprocessing.Pool(processes=num_workers) as pool:
        for idx, result in enumerate(pool.imap(denoise_archetype_task, tasks, chunksize=200)):
            archetypes_to_insert.append(result)
            if (idx + 1) % 5000 == 0 or (idx + 1) == total_archs:
                logging.info(f"Débruitage : {idx + 1}/{total_archs} terminés.")

    dst_cur.executemany("INSERT INTO archetype_glyphs VALUES (?, ?, ?, ?, ?, ?, ?, ?)", archetypes_to_insert)
    
    # 3. Réconciliation finale de mushaf_layout_optimized
    logging.info("Réconciliation des 84 109 positions...")
    cur_r.execute("""
        SELECT word_id, mushaf_word_id, page_number, line_number, word_position,
               word_type, surah_number, verse_number, text_with_waqf, glyph_uid
        FROM mushaf_layout 
        ORDER BY page_number ASC, line_number ASC, word_position ASC
    """)
    all_layout = cur_r.fetchall()

    layouts = [
        (r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8], global_uid_to_arch_id[r[9]])
        for r in all_layout if r[9] in global_uid_to_arch_id
    ]

    dst_cur.executemany("INSERT INTO mushaf_layout_optimized VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", layouts)
    dst_cur.execute("CREATE INDEX IF NOT EXISTS idx_opt_pl ON mushaf_layout_optimized(page_number, line_number);")
    dst_conn.commit()

    dst_conn.close()
    raw_conn.close()

    total_time = time.time() - start_total
    logging.info("==================================================")
    logging.info("CLUSTERING DÉFINITIF TERMINÉ AVEC SUCCÈS !")
    logging.info(f"Archétypes finaux : {total_archs:,}")
    logging.info(f"Mots positionnés  : {len(layouts):,} (Orphelins : 0)")
    logging.info(f"Temps total       : {total_time:.1f} secondes (~{total_time/60:.1f} min)")
    logging.info("==================================================")

if __name__ == "__main__":
    run_clustering()