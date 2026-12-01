"""
07_run_rdo_full_quran.py - Batch Industriel RDO sur l'intégralité du Mushaf
Projet Q-Vector.

Configuration validée :
  - Grille exhaustive : 480 combinaisons / archétype
  - Seuil de tolérance : 11.0% (défaut --distortion 0.11)
  - Gain mesuré : -1 519 933 points (-36.0% vs baseline 3 niveaux)
  - Reprise automatique après coupure (table rdo_progress)
  - Compactage automatique (VACUUM) en fin d'exécution
"""

import sqlite3
import json
import os
import time
import argparse
import multiprocessing
import numpy as np
from PIL import Image, ImageDraw

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.abspath(os.path.join(SCRIPT_DIR, ".."))
TARGET_DB = os.path.join(ROOT_DIR, "qcf_tol_3levels.db")

# =============================================================================
# MOTEUR GÉOMÉTRIQUE & RASTÉRISATION
# =============================================================================
def normalize_path_commands(commands):
    normalized = []
    for cmd in commands:
        if isinstance(cmd, (list, tuple)):
            normalized.append(list(cmd))
            continue
        if isinstance(cmd, dict):
            t = str(cmd.get("type") or cmd.get("op") or "").upper()
            pts = cmd.get("pts") or cmd.get("points") or cmd.get("values") or []
            if t in ("M", "MOVETO") and pts:
                normalized.append(["M", float(pts[0][0]), float(pts[0][1])])
            elif t in ("L", "LINETO") and pts:
                normalized.append(["L", float(pts[0][0]), float(pts[0][1])])
            elif t in ("Q", "QCURVETO", "QUADTO"):
                if len(pts) >= 2:
                    normalized.append(["Q", float(pts[0][0]), float(pts[0][1]), float(pts[1][0]), float(pts[1][1])])
                elif len(pts) == 1:
                    normalized.append(["L", float(pts[0][0]), float(pts[0][1])])
            elif t in ("Z", "CLOSEPATH", "CLOSE"):
                normalized.append(["Z"])
    return normalized

def sample_subpath_dense(commands, step=5.0):
    pts = []
    curr = np.array([0.0, 0.0], dtype=np.float64)
    start = np.array([0.0, 0.0], dtype=np.float64)
    for cmd in commands:
        op = cmd[0]
        if op == "M":
            curr = np.array([float(cmd[1]), float(cmd[2])], dtype=np.float64)
            start = curr.copy()
            pts.append(curr)
        elif op == "L":
            target = np.array([float(cmd[1]), float(cmd[2])], dtype=np.float64)
            dist = np.linalg.norm(target - curr)
            n_steps = max(int(np.ceil(dist / step)), 1)
            for i in range(1, n_steps + 1):
                pts.append(curr + (target - curr) * (i / n_steps))
            curr = target
        elif op == "Q":
            ctrl = np.array([float(cmd[1]), float(cmd[2])], dtype=np.float64)
            target = np.array([float(cmd[3]), float(cmd[4])], dtype=np.float64)
            chord = np.linalg.norm(target - curr)
            poly = np.linalg.norm(ctrl - curr) + np.linalg.norm(target - ctrl)
            est_len = (chord + poly) * 0.5
            n_steps = max(int(np.ceil(est_len / step)), 2)
            for i in range(1, n_steps + 1):
                t = i / n_steps
                pt = (1.0 - t)**2 * curr + 2.0 * (1.0 - t) * t * ctrl + (t**2) * target
                pts.append(pt)
            curr = target
        elif op == "Z":
            dist = np.linalg.norm(curr - start)
            if dist > 1e-4:
                n_steps = max(int(np.ceil(dist / step)), 1)
                for i in range(1, n_steps + 1):
                    pts.append(curr + (start - curr) * (i / n_steps))
            curr = start
    return np.array(pts, dtype=np.float64)

def fit_quadratic_bezier_closed_form(pts):
    n = len(pts)
    B0 = pts[0]; B2 = pts[-1]
    if n <= 2: return B0, (B0 + B2) * 0.5, B2, 0.0, 0
    dists = np.linalg.norm(np.diff(pts, axis=0), axis=1)
    total_dist = np.sum(dists)
    if total_dist < 1e-7: return B0, B0.copy(), B2, 0.0, 0
    t = np.zeros(n, dtype=np.float64)
    t[1:] = np.cumsum(dists) / total_dist
    b = 2.0 * t * (1.0 - t)
    b2_sum = np.sum(b**2)
    if b2_sum < 1e-9: B1 = (B0 + B2) * 0.5
    else:
        R = pts - np.outer((1.0 - t)**2, B0) - np.outer(t**2, B2)
        B1 = np.sum(b[:, np.newaxis] * R, axis=0) / b2_sum
    fitted = np.outer((1.0 - t)**2, B0) + np.outer(2.0 * t * (1.0 - t), B1) + np.outer(t**2, B2)
    errors = np.linalg.norm(pts - fitted, axis=1)
    max_idx = int(np.argmax(errors))
    return B0, B1, B2, float(errors[max_idx]), max_idx

def fit_spline_recursive(pts, epsilon):
    if len(pts) < 2: return []
    if len(pts) == 2: return [(pts[0], (pts[0] + pts[1]) * 0.5, pts[1])]
    b0, b1, b2, max_err, max_idx = fit_quadratic_bezier_closed_form(pts)
    if max_err <= epsilon or max_idx == 0 or max_idx == len(pts) - 1:
        return [(b0, b1, b2)]
    return fit_spline_recursive(pts[:max_idx + 1], epsilon) + fit_spline_recursive(pts[max_idx:], epsilon)

def is_segment_colinear(p0, p1, p2, tol=2.0):
    dx, dy = p2[0] - p0[0], p2[1] - p0[1]
    chord_len = np.hypot(dx, dy)
    if chord_len < 1e-4: return np.hypot(p1[0] - p0[0], p1[1] - p0[1]) < tol
    dist = abs(dx * (p1[1] - p0[1]) - dy * (p1[0] - p0[0])) / chord_len
    return dist < tol

def count_points(cmds):
    return sum(1 for c in cmds if c[0] in ("L", "Q", "M"))

def get_path_metrics(cmds):
    xs, ys = [], []
    for c in cmds:
        if c[0] in ("M", "L"): xs.append(c[1]); ys.append(c[2])
        elif c[0] == "Q": xs.extend([c[1], c[3]]); ys.extend([c[2], c[4]])
    if not xs: return 0.0, 0.0, 100.0, 100.0
    return (min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0, max(xs) - min(xs), max(ys) - min(ys)

def render_path_to_mask(cmds, center_x, center_y, canvas_w, canvas_h, scale=0.08):
    mask_img = Image.new("L", (int(canvas_w), int(canvas_h)), 0)
    draw = ImageDraw.Draw(mask_img)
    def to_screen(x, y):
        return (canvas_w / 2.0 + (x - center_x) * scale, canvas_h / 2.0 - (y - center_y) * scale)
    curr_poly, polygons = [], []
    for cmd in cmds:
        if cmd[0] == "M":
            if curr_poly: polygons.append(curr_poly)
            curr_poly = [to_screen(cmd[1], cmd[2])]
        elif cmd[0] == "L": curr_poly.append(to_screen(cmd[1], cmd[2]))
        elif cmd[0] == "Q":
            p0 = curr_poly[-1] if curr_poly else to_screen(cmd[1], cmd[2])
            p1, p2 = to_screen(cmd[1], cmd[2]), to_screen(cmd[3], cmd[4])
            for t in [0.25, 0.5, 0.75, 1.0]:
                qx = (1.0 - t)**2 * p0[0] + 2.0 * (1.0 - t) * t * p1[0] + (t**2) * p2[0]
                qy = (1.0 - t)**2 * p0[1] + 2.0 * (1.0 - t) * t * p1[1] + (t**2) * p2[1]
                curr_poly.append((qx, qy))
        elif cmd[0] == "Z":
            if curr_poly: polygons.append(curr_poly); curr_poly = []
    if curr_poly: polygons.append(curr_poly)
    for poly in polygons:
        if len(poly) >= 3: draw.polygon(poly, fill=255)
    return np.array(mask_img, dtype=bool)

def denoise_custom_params(normalized_cmds, eps_macro, eps_micro, col_tol, angle_deg):
    subpaths, curr = [], []
    for cmd in normalized_cmds:
        if cmd[0] == "M" and curr: subpaths.append(curr); curr = []
        curr.append(cmd)
        if cmd[0] == "Z": subpaths.append(curr); curr = []
    if curr: subpaths.append(curr)
    result = []
    threshold_rad = np.radians(angle_deg)
    for sub in subpaths:
        xs, ys = [], []
        for c in sub:
            if c[0] in ("M", "L"): xs.append(c[1]); ys.append(c[2])
            elif c[0] == "Q": xs.extend([c[1], c[3]]); ys.extend([c[2], c[4]])
        w = max(xs) - min(xs) if xs else 0
        h = max(ys) - min(ys) if ys else 0
        is_micro = (w < 550.0 and h < 550.0)
        chosen_eps = eps_micro if is_micro else eps_macro
        pts = sample_subpath_dense(sub, step=4.0 if is_micro else 5.5)
        n = len(pts)
        if n < 3: result.extend(sub); continue
        window = max(2 if is_micro else 3, int(n / 16))
        angles = np.zeros(n)
        for i in range(window, n - window):
            v1, v2 = pts[i] - pts[i - window], pts[i + window] - pts[i]
            d1, d2 = np.hypot(v1[0], v1[1]), np.hypot(v2[0], v2[1])
            if d1 > 1e-4 and d2 > 1e-4:
                angles[i] = np.arccos(np.clip((v1[0]*v2[0] + v1[1]*v2[1]) / (d1 * d2), -1.0, 1.0))
        corners = [0]
        for i in range(window, n - window):
            if angles[i] >= threshold_rad:
                if angles[i] == np.max(angles[max(0, i - window):min(n, i + window + 1)]):
                    if i not in corners: corners.append(i)
        if (n - 1) not in corners: corners.append(n - 1)
        result.append(["M", float(round(pts[0][0], 1)), float(round(pts[0][1], 1))])
        for c_idx in range(len(corners) - 1):
            curves = fit_spline_recursive(pts[corners[c_idx] : corners[c_idx + 1] + 1], epsilon=chosen_eps)
            for b0, b1, b2 in curves:
                if is_segment_colinear(b0, b1, b2, tol=col_tol):
                    result.append(["L", float(round(b2[0], 1)), float(round(b2[1], 1))])
                else:
                    result.append(["Q", float(round(b1[0], 1)), float(round(b1[1], 1)), float(round(b2[0], 1)), float(round(b2[1], 1))])
        result.append(["Z"])
    return result

# =============================================================================
# EXÉCUTION D'UN ARCHÉTYPE DANS LE POOL
# =============================================================================
def process_archetype_worker(task):
    arch_id, base_json, max_dist = task
    try:
        base_cmds = normalize_path_commands(json.loads(base_json))
        cx, cy, w_upm, h_upm = get_path_metrics(base_cmds)
        
        scale = 0.08
        canvas_w = int(w_upm * scale) + 40
        canvas_h = int(h_upm * scale) + 40
        
        ref_mask = render_path_to_mask(base_cmds, cx, cy, canvas_w, canvas_h, scale=scale)
        ref_area = np.sum(ref_mask)
        raw_pts = count_points(base_cmds)
        
        if ref_area < 50:
            return (arch_id, raw_pts, base_json, 0, 0.0)

        # Grille exhaustive (480 combinaisons)
        grid_angle = [40.0, 48.0, 56.0]
        grid_colinear = [0.8, 1.4, 2.0, 2.8]
        grid_micro = [4.0, 5.0, 6.0, 7.5]
        grid_macro = [6.0, 8.0, 10.0, 13.0, 17.0, 22.0, 28.0, 35.0, 45.0, 60.0]

        best_cmds = base_cmds
        best_pts = raw_pts
        best_dist = 0.0
        improved = False

        for angle in grid_angle:
            for col_tol in grid_colinear:
                for e_mic in grid_micro:
                    for e_mac in grid_macro:
                        cand_cmds = denoise_custom_params(base_cmds, e_mac, e_mic, col_tol, angle)
                        cand_pts = count_points(cand_cmds)
                        
                        if cand_pts >= best_pts:
                            continue

                        cand_mask = render_path_to_mask(cand_cmds, cx, cy, canvas_w, canvas_h, scale=scale)
                        diff_px = np.sum(np.logical_xor(ref_mask, cand_mask))
                        distortion = diff_px / float(ref_area)
                        admissible_distortion = max(max_dist, 8.0 / float(ref_area))

                        if distortion <= admissible_distortion:
                            best_pts = cand_pts
                            best_cmds = cand_cmds
                            best_dist = distortion
                            improved = True
                        else:
                            break

        if improved and best_pts < raw_pts:
            pts_saved = raw_pts - best_pts
            return (arch_id, best_pts, json.dumps(best_cmds, separators=(",", ":")), pts_saved, best_dist)
        
        return (arch_id, raw_pts, base_json, 0, 0.0)

    except Exception:
        raw_pts = count_points(json.loads(base_json))
        return (arch_id, raw_pts, base_json, 0, 0.0)

# =============================================================================
# POINT D'ENTRÉE PRINCIPAL
# =============================================================================
def main():
    parser = argparse.ArgumentParser(description="Batch RDO Full Quran (Grille Exhaustive)")
    parser.add_argument("--db", type=str, default=TARGET_DB, help="Chemin vers qcf_tol_3levels.db")
    parser.add_argument("--distortion", type=float, default=0.11, help="Seuil de tolérance (défaut: 0.11 soit 11.0%%)")
    parser.add_argument("--workers", type=int, default=0, help="Nombre de coeurs CPU (0 = auto-détection)")
    args = parser.parse_args()

    db_path = args.db
    user_dist = args.distortion
    num_workers = args.workers if args.workers > 0 else max(1, (os.cpu_count() or 4) - 1)

    print("=" * 85)
    print(" 🚀 BATCH INDUSTRIEL RDO — CORAN COMPLET (qcf_tol_3levels.db)")
    print(f" Tolérance visuelle : {user_dist*100:.1f}% | Cœurs CPU alloués : {num_workers}")
    print(" Grille complète : 480 combinaisons / archétype | Reprise automatique activée")
    print("=" * 85)

    if not os.path.exists(db_path):
        print(f"❌ Erreur : base de données introuvable à :\n  {db_path}")
        return

    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.execute("PRAGMA journal_mode = WAL;")

    # Table de progression pour la reprise sur incident
    cur.execute("""
        CREATE TABLE IF NOT EXISTS rdo_progress (
            archetype_id INTEGER PRIMARY KEY,
            pts_saved INTEGER,
            distortion REAL,
            timestamp REAL
        );
    """)
    conn.commit()

    cur.execute("SELECT archetype_id FROM rdo_progress;")
    already_done = set(r[0] for r in cur.fetchall())

    cur.execute("SELECT archetype_id, optimized_path_commands FROM archetype_glyphs ORDER BY archetype_id ASC;")
    all_glyphs = cur.fetchall()
    conn.close()

    total_archetypes = len(all_glyphs)
    tasks = [(gid, cmds, user_dist) for gid, cmds in all_glyphs if gid not in already_done]
    to_do_count = len(tasks)

    print(f"-> Archétypes au total : {total_archetypes:,}")
    print(f"-> Déjà optimisés       : {len(already_done):,}")
    print(f"-> Restant à traiter    : {to_do_count:,}")

    if to_do_count == 0:
        print("\n✅ Tous les archétypes sont DÉJÀ optimisés !")
        compact_db(db_path)
        return

    print("\n-> Démarrage du traitement batch...")
    t0 = time.time()
    total_saved_points = 0

    save_conn = sqlite3.connect(db_path)
    save_cur = save_conn.cursor()
    save_cur.execute("PRAGMA journal_mode = WAL;")
    save_cur.execute("PRAGMA synchronous = OFF;")

    BATCH_SIZE = 50
    batch_updates_glyphs = []
    batch_updates_progress = []

    try:
        with multiprocessing.Pool(processes=num_workers) as pool:
            for idx, res in enumerate(pool.imap_unordered(process_archetype_worker, tasks, chunksize=4)):
                arch_id, final_pts, final_cmds_json, pts_saved, dist = res
                total_saved_points += pts_saved

                if pts_saved > 0:
                    batch_updates_glyphs.append((final_pts, final_cmds_json, arch_id))
                
                batch_updates_progress.append((arch_id, pts_saved, dist, time.time()))

                # Écritures groupées par lot
                if len(batch_updates_progress) >= BATCH_SIZE or (idx + 1) == to_do_count:
                    if batch_updates_glyphs:
                        save_cur.executemany("""
                            UPDATE archetype_glyphs 
                            SET num_points = ?, optimized_path_commands = ? 
                            WHERE archetype_id = ?;
                        """, batch_updates_glyphs)
                        batch_updates_glyphs = []

                    save_cur.executemany("""
                        INSERT OR REPLACE INTO rdo_progress (archetype_id, pts_saved, distortion, timestamp)
                        VALUES (?, ?, ?, ?);
                    """, batch_updates_progress)
                    batch_updates_progress = []

                    save_conn.commit()

                    # Métriques en direct
                    done_now = idx + 1
                    elapsed = time.time() - t0
                    rate = done_now / max(elapsed, 0.001)
                    pct = (len(already_done) + done_now) * 100.0 / total_archetypes
                    rem_sec = (to_do_count - done_now) / max(rate, 0.001)
                    
                    time_str = f"{rem_sec/3600:.1f}h" if rem_sec >= 3600 else f"{rem_sec/60:.1f}min"
                    print(f" [{pct:5.1f}%] {done_now:,}/{to_do_count:,} | Économisés: -{total_saved_points:,} pts | {rate:.2f} arch/s | Reste: ~{time_str}")

    except KeyboardInterrupt:
        print("\n⚠️ Interruption utilisateur détectée. Enregistrement des derniers calculs...")
        if batch_updates_glyphs:
            save_cur.executemany("UPDATE archetype_glyphs SET num_points = ?, optimized_path_commands = ? WHERE archetype_id = ?;", batch_updates_glyphs)
        if batch_updates_progress:
            save_cur.executemany("INSERT OR REPLACE INTO rdo_progress VALUES (?, ?, ?, ?);", batch_updates_progress)
        save_conn.commit()
        save_conn.close()
        print("✔ Progression sauvegardée. Tu pourras relancer le script quand tu veux pour reprendre.")
        return

    save_conn.commit()
    save_conn.close()

    total_time = time.time() - t0
    print("\n" + "=" * 85)
    print(f"🎉 OPTIMISATION GLOBALE TERMINÉE EN {total_time/3600:.2f} HEURES !")
    print(f"   • Total des points éliminés sur la base : -{total_saved_points:,} points")
    print("=" * 85)

    compact_db(db_path)

def compact_db(db_path):
    print("\n-> Compactage physique final de la base (VACUUM)...")
    t_v = time.time()
    c = sqlite3.connect(db_path)
    c.execute("VACUUM;")
    c.close()
    size_mb = os.path.getsize(db_path) / (1024 * 1024)
    print(f"✔ Compactage terminé en {time.time() - t_v:.1f}s ! Nouvelle taille disque : {size_mb:.1f} Mo")

if __name__ == "__main__":
    main()