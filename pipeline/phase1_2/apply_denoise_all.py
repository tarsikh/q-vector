"""
apply_denoise_all.py - Débruitage Calibré V2 sur l'ensemble des 27 597 archétypes
Intègre la réduction polygonale des micro-contours et l'aplatissement des lignes quasi-droites.
100% compatible NumPy 2.0+ & multi-cœurs.
Projet Q-Vector.
"""

import sqlite3
import json
import os
import time
import multiprocessing
import numpy as np

from denoise_bezier import normalize_path_commands, sample_subpath_dense, fit_spline_recursive

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.abspath(os.path.join(SCRIPT_DIR, "..", ".."))
OPT_DB = os.path.join(ROOT_DIR, "qcf_optimized.db")

def rdp_polygon_2d(pts, epsilon=4.5):
    """Réduction polygonale Ramer-Douglas-Peucker en 2D native (NumPy 2.0+ safe)."""
    if len(pts) < 3:
        return pts

    p1 = pts[0]
    p2 = pts[-1]
    dx = p2[0] - p1[0]
    dy = p2[1] - p1[1]
    line_len = np.hypot(dx, dy)

    if line_len < 1e-4:
        d = np.hypot(pts[:, 0] - p1[0], pts[:, 1] - p1[1])
    else:
        d = np.abs(dx * (p1[1] - pts[:, 1]) - dy * (p1[0] - pts[:, 0])) / line_len

    max_idx = int(np.argmax(d))
    max_d = d[max_idx]

    if max_d > epsilon:
        left = rdp_polygon_2d(pts[:max_idx + 1], epsilon)
        right = rdp_polygon_2d(pts[max_idx:], epsilon)
        return np.vstack((left[:-1], right))
    else:
        return np.vstack((p1, p2))

def optimize_subpath_calibrated(sub):
    pts = sample_subpath_dense(sub, step=6.0)
    n = len(pts)
    if n < 3:
        return sub

    xs = pts[:, 0]
    ys = pts[:, 1]
    w = np.max(xs) - np.min(xs)
    h = np.max(ys) - np.min(ys)
    perimeter = np.sum(np.linalg.norm(np.diff(pts, axis=0), axis=1))

    # ÉTAGE 1 : MICRO-CONTOURS (Points diacritiques, voyelles simples Fatha/Kasra/Wasla)
    if (w < 550.0 and h < 550.0) or perimeter < 1100.0:
        simplified = rdp_polygon_2d(pts, epsilon=4.5)
        if len(simplified) < 3:
            simplified = pts[::max(1, len(pts)//4)]

        if len(simplified) > 5:
            indices = np.linspace(0, len(simplified) - 1, 5, dtype=int)
            simplified = simplified[indices]

        cmds = [["M", float(round(simplified[0][0], 1)), float(round(simplified[0][1], 1))]]
        for pt in simplified[1:]:
            cmds.append(["L", float(round(pt[0], 1)), float(round(pt[1], 1))])
        cmds.append(["Z"])
        return cmds

    # ÉTAGE 2 : GRANDS CONTOURS (Corps de lettre / Rasm)
    window = max(3, int(n / 16))
    threshold_rad = np.radians(45.0)
    angles = np.zeros(n)
    for i in range(window, n - window):
        v1 = pts[i] - pts[i - window]
        v2 = pts[i + window] - pts[i]
        d1, d2 = np.linalg.norm(v1), np.linalg.norm(v2)
        if d1 > 1e-4 and d2 > 1e-4:
            angles[i] = np.arccos(np.clip(np.dot(v1, v2) / (d1 * d2), -1.0, 1.0))

    corners = [0]
    for i in range(window, n - window):
        if angles[i] >= threshold_rad:
            if angles[i] == np.max(angles[max(0, i - window):min(n, i + window + 1)]):
                if i not in corners:
                    corners.append(i)
    if (n - 1) not in corners:
        corners.append(n - 1)

    cmds = [["M", float(round(pts[0][0], 1)), float(round(pts[0][1], 1))]]
    for c_idx in range(len(corners) - 1):
        seg_pts = pts[corners[c_idx] : corners[c_idx + 1] + 1]
        curves = fit_spline_recursive(seg_pts, epsilon=12.0)

        for b0, b1, b2 in curves:
            # ÉTAGE 3 : Aplatissement des lignes quasi-droites
            chord = b2 - b0
            chord_len = np.hypot(chord[0], chord[1])
            if chord_len < 1e-4:
                dist_ctrl = np.hypot(b1[0] - b0[0], b1[1] - b0[1])
            else:
                dist_ctrl = abs(chord[0] * (b1[1] - b0[1]) - chord[1] * (b1[0] - b0[0])) / chord_len

            if dist_ctrl <= 2.5:
                cmds.append(["L", float(round(b2[0], 1)), float(round(b2[1], 1))])
            else:
                cmds.append(["Q", float(round(b1[0], 1)), float(round(b1[1], 1)), float(round(b2[0], 1)), float(round(b2[1], 1))])

    cmds.append(["Z"])
    return cmds

def denoise_single_archetype(task):
    arch_id, raw_json = task
    try:
        raw_cmds = json.loads(raw_json)
        normalized = normalize_path_commands(raw_cmds)

        subpaths = []
        curr = []
        for cmd in normalized:
            if cmd[0] == "M" and curr:
                subpaths.append(curr)
                curr = []
            curr.append(cmd)
            if cmd[0] == "Z":
                subpaths.append(curr)
                curr = []
        if curr:
            subpaths.append(curr)

        result = []
        for sub in subpaths:
            result.extend(optimize_subpath_calibrated(sub))

        num_pts = sum(1 for c in result if c[0] in ("L", "Q", "M"))
        return (arch_id, num_pts, json.dumps(result, separators=(",", ":")))
    except Exception:
        return (arch_id, 0, raw_json)

def main():
    t0 = time.time()
    print("=" * 85)
    print(" APPLICATION GLOBALE DU DÉBRUITAGE CALIBRÉ V2 (27 597 ARCHÉTYPES)")
    print("=" * 85)

    conn = sqlite3.connect(OPT_DB)
    cur = conn.cursor()
    cur.execute("SELECT archetype_id, optimized_path_commands FROM archetype_glyphs ORDER BY archetype_id ASC;")
    tasks = cur.fetchall()
    total_tasks = len(tasks)
    conn.close()

    num_workers = max(1, (os.cpu_count() or 4) - 1)
    print(f"-> Traitement en parallèle sur {num_workers} cœurs CPU...")

    results = []
    with multiprocessing.Pool(processes=num_workers) as pool:
        for idx, res in enumerate(pool.imap(denoise_single_archetype, tasks, chunksize=250)):
            results.append(res)
            if (idx + 1) % 5000 == 0 or (idx + 1) == total_tasks:
                elapsed = time.time() - t0
                pct = (idx + 1) * 100.0 / total_tasks
                print(f"   Progression : {idx + 1:,} / {total_tasks:,} ({pct:.1f}%) en {elapsed:.1f}s...")

    print("-> Sauvegarde dans qcf_optimized.db...")
    conn = sqlite3.connect(OPT_DB)
    cur = conn.cursor()
    cur.execute("PRAGMA journal_mode = WAL;")
    cur.execute("PRAGMA synchronous = OFF;")

    cur.executemany("""
        UPDATE archetype_glyphs 
        SET num_points = ?, optimized_path_commands = ? 
        WHERE archetype_id = ?;
    """, [(r[1], r[2], r[0]) for r in results])
    conn.commit()

    cur.execute("SELECT AVG(num_points), SUM(num_points) FROM archetype_glyphs;")
    avg_pts, total_pts = cur.fetchone()
    conn.close()

    total_time = time.time() - t0
    print("-" * 85)
    print(f"✅ DÉBRUITAGE V2 TERMINÉ EN {total_time:.1f}s (~{total_time/60:.1f} min) !")
    print(f"   • Nouvelle moyenne de points : {avg_pts:.1f} pts / mot")
    print(f"   • Total des points restants  : {total_pts:,} pts")
    print("=" * 85)

if __name__ == "__main__":
    main()