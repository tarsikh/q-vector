"""
enrich_waqf_column.py - Injection officielle des signes de Waqf depuis la table ayahs
Crée et peuple la colonne text_with_waqf dans mushaf_layout.
Projet Q-Vector (Phase 2).
"""

import os
import sqlite3
import re
import time
import pymysql

DB_CONFIG = {
    "host": "127.0.0.1",
    "port": 3306,
    "user": "root",
    "password": "",
    "database": "quran_static",
    "charset": "utf8mb4",
}

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
SQLITE_PATH = os.path.join(ROOT_DIR, "qcf_raw_extracted.db")

WAQF_CHARS = set(['ۖ', 'ۗ', 'ۘ', 'ۙ', 'ۚ', 'ۛ'])

def strip_tashkeel(text):
    """Squelette consonantique (Rasm) pour alignement infaillible."""
    t = re.sub(r'[\u064B-\u065F\u0670\u06D6-\u06ED\u0610-\u061A\s]', '', text)
    t = re.sub(r'[إأآٱ]', 'ا', t)
    t = re.sub(r'ى', 'ي', t)
    t = re.sub(r'ة', 'ه', t)
    return t

def tokenize_ayah_text(ayah_text):
    """Découpe le verset en mots et rattache les signes de Waqf au mot qui précède."""
    raw_tokens = ayah_text.split()
    tokens = []
    for t in raw_tokens:
        if not t or t.isdigit():
            continue
        # Si le token n'est qu'un signe de pause isolé, on le colle au mot précédent
        if all(c in WAQF_CHARS for c in t) and tokens:
            tokens[-1] += t
        else:
            tokens.append(t)
    return tokens

def align_tokens_to_layout(tokens, layout_words):
    """Aligne les tokens officiels du verset avec les mots physiques de la mise en page."""
    n_tok = len(tokens)
    n_lay = len(layout_words)

    if n_tok == n_lay:
        return [(tokens[i], layout_words[i]["id"]) for i in range(n_lay)]

    # Alignement par squelette en cas de différence de découpage mineure
    tok_skels = [strip_tashkeel(t) for t in tokens]
    lay_skels = [strip_tashkeel(w["text"]) for w in layout_words]

    assignments = []
    t_idx = 0
    for l_idx in range(n_lay):
        l_skel = lay_skels[l_idx]
        best_t = t_idx
        found = False
        for s_t in range(t_idx, min(t_idx + 4, n_tok)):
            if tok_skels[s_t] == l_skel or l_skel in tok_skels[s_t] or tok_skels[s_t] in l_skel:
                best_t = s_t
                found = True
                break
        if found:
            assignments.append((tokens[best_t], layout_words[l_idx]["id"]))
            t_idx = best_t + 1
        else:
            assignments.append((layout_words[l_idx]["text"], layout_words[l_idx]["id"]))

    return assignments

def main():
    t0 = time.time()
    print("=" * 80)
    print(" INJECTION OFFICIELLE DES SIGNES DE WAQF DEPUIS LA TABLE AYAHS")
    print("=" * 80)

    # 1. Connexions
    print("-> Connexion a MariaDB et SQLite...")
    m_conn = pymysql.connect(**DB_CONFIG)
    m_cur = m_conn.cursor()
    s_conn = sqlite3.connect(SQLITE_PATH)
    s_cur = s_conn.cursor()

    # 2. Ajout de la colonne text_with_waqf dans les deux bases
    print("-> Création de la colonne text_with_waqf...")
    try:
        m_cur.execute("ALTER TABLE mushaf_layout ADD COLUMN text_with_waqf VARCHAR(255) DEFAULT NULL;")
        m_conn.commit()
    except pymysql.err.OperationalError as e:
        if e.args[0] != 1060: raise e  # Ignore si existe déjà

    try:
        s_cur.execute("ALTER TABLE mushaf_layout ADD COLUMN text_with_waqf TEXT DEFAULT NULL;")
        s_conn.commit()
    except sqlite3.OperationalError:
        pass  # Ignore si existe déjà

    # 3. Récupération des 6 236 versets officiels
    print("-> Lecture des 6 236 versets de la table ayahs...")
    m_cur.execute("SELECT surah_id, verse_number, text FROM ayahs ORDER BY surah_id ASC, verse_number ASC;")
    all_ayahs = m_cur.fetchall()

    # 4. Récupération des mots physiques de mushaf_layout
    print("-> Indexation des mots de mushaf_layout...")
    m_cur.execute("""
        SELECT id, surah_number, verse_number, word_type, arabic_text
        FROM mushaf_layout
        ORDER BY id ASC;
    """)
    all_layout = m_cur.fetchall()

    # Regroupement des mots par (surah, verse)
    words_by_verse = {}
    non_word_updates = []
    for r in all_layout:
        row_id, s_num, v_num, w_type, a_text = r[0], r[1], r[2], r[3], r[4]
        if w_type == 'word' and s_num and v_num:
            words_by_verse.setdefault((s_num, v_num), []).append({"id": row_id, "text": a_text})
        else:
            # Pour les en-têtes, bismillahs, rosaces : on conserve le texte d'origine
            non_word_updates.append((a_text, row_id))

    # 5. Alignement et injection des signes de Waqf
    print("-> Alignement mot-à-mot des signes de Waqf...")
    updates = []
    waqf_count = 0

    for s_id, v_num, ayah_text in all_ayahs:
        lay_words = words_by_verse.get((s_id, v_num), [])
        if not lay_words:
            continue

        tokens = tokenize_ayah_text(ayah_text)
        aligned = align_tokens_to_layout(tokens, lay_words)

        for text_val, row_id in aligned:
            updates.append((text_val, row_id))
            if any(c in WAQF_CHARS for c in text_val):
                waqf_count += 1

    updates.extend(non_word_updates)

    # 6. Mise à jour dans MariaDB et SQLite
    print(f"-> Sauvegarde de {len(updates)} mots enrichis (dont {waqf_count} mots avec signe de Waqf)...")
    m_cur.executemany("UPDATE mushaf_layout SET text_with_waqf = %s WHERE id = %s;", updates)
    m_conn.commit()

    s_cur.executemany("UPDATE mushaf_layout SET text_with_waqf = ? WHERE word_id = ?;", updates)
    s_conn.commit()

    m_conn.close()
    s_conn.close()

    print("\n" + "-" * 80)
    print(f"✅ SYNCHRONISATION TERMINÉE AVEC SUCCÈS EN {time.time() - t0:.2f} SECONDES !")
    print(f"   • {waqf_count} mots portent désormais leur signe de Waqf officiel.")
    print("   • Les tables mushaf_layout (MariaDB & SQLite) sont enrichies.")
    print("-" * 80 + "\n")

if __name__ == "__main__":
    main()