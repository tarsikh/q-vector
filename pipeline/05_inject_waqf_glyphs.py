"""
inject_waqf_glyphs.py - Injection officielle des 5 signes de Waqf validés
Projet Q-Vector.
"""

import sqlite3
import json
import os

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.abspath(os.path.join(SCRIPT_DIR, ".."))
OPT_DB = os.path.join(ROOT_DIR, "qcf_optimized.db")
TARGET_DB = os.path.join(ROOT_DIR, "qcf_tol_3levels.db")

EXEMPLARY_WORDS = [
    (1, "ۚ", "Jim", 9771),
    (2, "ۗ", "Qale", 5395),
    (3, "ۖ", "Sale", 14214),
    (4, "ۘ", "Mim", 9405),
    (5, "ۛ", "3dots", 99),
]

def split_into_contours(commands):
    contours, curr = [], []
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
    return (min(xs), min(ys), max(xs), max(ys)) if xs else (0.0, 0.0, 100.0, 100.0)

def extract_surgical_waqf_indices(bboxes, waqf_code):
    word_x_min = min(b[0] for b in bboxes)
    word_x_max = max(b[2] for b in bboxes)
    word_w = word_x_max - word_x_min
    left_limit_x = word_x_min + (0.46 * word_w if word_w > 1200.0 else 0.70 * word_w)

    left_cands = [i for i, b in enumerate(bboxes) if ((b[0]+b[2])/2.0) <= left_limit_x and b[3] >= 750.0]
    if not left_cands: return set()

    waqf_indices = set()

    if waqf_code == 1:
        body_cands = [i for i in left_cands if (bboxes[i][3]-bboxes[i][1]) >= 300.0 and (bboxes[i][2]-bboxes[i][0]) >= 200.0]
        if body_cands:
            body_cands.sort(key=lambda i: bboxes[i][3], reverse=True)
            j_idx = body_cands[0]; waqf_indices.add(j_idx)
            jx1, jy1, jx2, jy2 = bboxes[j_idx]
            for i in left_cands:
                if i == j_idx: continue
                b = bboxes[i]
                if (b[2]-b[0]) <= 320.0 and (b[3]-b[1]) <= 320.0:
                    cx = (b[0]+b[2])/2.0; cy = (b[1]+b[3])/2.0
                    if (jx1 - 50 <= cx <= jx2 + 50) and (jy1 <= cy <= jy2):
                        waqf_indices.add(i); break

    elif waqf_code == 2:
        body_cands = [i for i in left_cands if (bboxes[i][2]-bboxes[i][0]) >= 300.0 and (bboxes[i][3]-bboxes[i][1]) >= 300.0]
        if body_cands:
            body_cands.sort(key=lambda i: bboxes[i][3], reverse=True)
            q_idx = body_cands[0]; waqf_indices.add(q_idx)
            qx1, qy1, qx2, qy2 = bboxes[q_idx]
            for i in left_cands:
                if i == q_idx: continue
                b = bboxes[i]
                if (b[2]-b[0]) <= 350.0 and (b[3]-b[1]) <= 350.0 and b[1] >= qy2 - 380.0:
                    if abs((b[0]+b[2])/2.0 - (qx1+qx2)/2.0) <= 450.0:
                        waqf_indices.add(i)

    elif waqf_code == 3:
        body_cands = [i for i in left_cands if (bboxes[i][2]-bboxes[i][0]) >= 300.0 and (bboxes[i][3]-bboxes[i][1]) >= 250.0]
        if body_cands:
            body_cands.sort(key=lambda i: bboxes[i][3], reverse=True)
            waqf_indices.add(body_cands[0])

    elif waqf_code == 4:
        body_cands = [i for i in left_cands if (bboxes[i][3]-bboxes[i][1]) >= 350.0 and (bboxes[i][2]-bboxes[i][0]) >= 250.0]
        if body_cands:
            body_cands.sort(key=lambda i: bboxes[i][3], reverse=True)
            m_idx = body_cands[0]; waqf_indices.add(m_idx)
            mx1, my1, mx2, my2 = bboxes[m_idx]
            for i in left_cands:
                if i == m_idx: continue
                b = bboxes[i]
                if (b[2]-b[0]) <= 320.0 and (b[3]-b[1]) <= 320.0:
                    if (mx1 - 30 <= b[0] and b[2] <= mx2 + 30 and b[1] >= my2 - 450.0 and b[3] <= my2 + 50.0):
                        waqf_indices.add(i)

    elif waqf_code == 5:
        dots = [i for i in left_cands if (bboxes[i][2]-bboxes[i][0]) <= 350.0 and (bboxes[i][3]-bboxes[i][1]) <= 350.0]
        dots.sort(key=lambda i: bboxes[i][3], reverse=True)
        waqf_indices = set(dots[:3])

    return waqf_indices

print("=" * 80)
print(" 📥 INJECTION DES 5 GLYPHES DE WAQF DANS qcf_tol_3levels.db")
print("=" * 80)

conn_opt = sqlite3.connect(OPT_DB)
cur_opt = conn_opt.cursor()

conn_target = sqlite3.connect(TARGET_DB)
cur_target = conn_target.cursor()

cur_target.execute("DROP TABLE IF EXISTS waqf_glyphs;")
cur_target.execute("""
    CREATE TABLE waqf_glyphs (
        waqf_code INTEGER PRIMARY KEY,
        waqf_char TEXT,
        name TEXT,
        width REAL,
        height REAL,
        path_commands TEXT
    );
""")

for code, char, name, gid in EXEMPLARY_WORDS:
    cur_opt.execute("SELECT optimized_path_commands FROM archetype_glyphs WHERE archetype_id = ?;", (gid,))
    row = cur_opt.fetchone()
    cmds = json.loads(row[0])
    contours = split_into_contours(cmds)
    bboxes = [get_contour_bbox(c) for c in contours]

    waqf_indices = extract_surgical_waqf_indices(bboxes, code)
    waqf_c = [c for idx, c in enumerate(contours) if idx in waqf_indices]

    wb = [get_contour_bbox(c) for c in waqf_c]
    wx1, wx2 = min(b[0] for b in wb), max(b[2] for b in wb)
    wy1, wy2 = min(b[1] for b in wb), max(b[3] for b in wb)
    sign_w, sign_h = wx2 - wx1, wy2 - wy1
    cx = (wx1 + wx2) / 2.0
    cy = wy1 # Ancrage par le bas du signe

    # Normalisation : X centré à 0, Y commence à 0
    norm_cmds = []
    for c in waqf_c:
        for cmd in c:
            op = cmd[0]
            if op == "M":
                norm_cmds.append(["M", round(cmd[1] - cx, 1), round(cmd[2] - cy, 1)])
            elif op == "L":
                norm_cmds.append(["L", round(cmd[1] - cx, 1), round(cmd[2] - cy, 1)])
            elif op == "Q":
                norm_cmds.append(["Q", round(cmd[1] - cx, 1), round(cmd[2] - cy, 1), round(cmd[3] - cx, 1), round(cmd[4] - cy, 1)])
            elif op == "Z":
                norm_cmds.append(["Z"])

    cur_target.execute(
        "INSERT INTO waqf_glyphs VALUES (?, ?, ?, ?, ?, ?);",
        (code, char, name, round(sign_w, 1), round(sign_h, 1), json.dumps(norm_cmds, separators=(",", ":")))
    )
    print(f"  ✔ Code {code} [{char}] ({name}) enregistré : {sign_w:.1f}x{sign_h:.1f} UPM ({len(norm_cmds)} instructions)")

conn_target.commit()
conn_opt.close()
conn_target.close()

print("=" * 80)
print("✔ Table `waqf_glyphs` créée et scellée avec succès dans qcf_tol_3levels.db !")