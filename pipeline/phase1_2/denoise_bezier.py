"""
denoise_bezier.py - Moteur de débruitage variationnel et d'ajustement L_infinity (Phase 2)
Projet Q-Vector.
"""

from typing import List, Tuple, Union, Any
import json
import numpy as np

CommandType = List[Union[str, float]]


def normalize_path_commands(commands: List[Any]) -> List[CommandType]:
    normalized: List[CommandType] = []
    for cmd in commands:
        if isinstance(cmd, (list, tuple)):
            normalized.append(list(cmd))
            continue
        if isinstance(cmd, dict):
            t = str(cmd.get("type") or cmd.get("op") or "").upper()
            pts = cmd.get("pts") or cmd.get("points") or cmd.get("values") or []
            if t in ("M", "MOVETO"):
                if pts:
                    normalized.append(["M", float(pts[0][0]), float(pts[0][1])])
            elif t in ("L", "LINETO"):
                if pts:
                    normalized.append(["L", float(pts[0][0]), float(pts[0][1])])
            elif t in ("Q", "QCURVETO", "QUADTO"):
                if len(pts) >= 2:
                    normalized.append(["Q", float(pts[0][0]), float(pts[0][1]), float(pts[1][0]), float(pts[1][1])])
                elif len(pts) == 1:
                    normalized.append(["L", float(pts[0][0]), float(pts[0][1])])
            elif t in ("Z", "CLOSEPATH", "CLOSE"):
                normalized.append(["Z"])
    return normalized


def sample_subpath_dense(commands: List[CommandType], step: float = 4.0) -> np.ndarray:
    pts: List[np.ndarray] = []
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
                pt = (1.0 - t) ** 2 * curr + 2.0 * (1.0 - t) * t * ctrl + (t ** 2) * target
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


def detect_calligraphic_corners(pts: np.ndarray, angle_threshold_deg: float = 38.0, window: int = 4) -> List[int]:
    n = len(pts)
    if n < 2 * window + 1:
        return [0, n - 1]

    threshold_rad = np.radians(angle_threshold_deg)
    angles = np.zeros(n, dtype=np.float64)

    for i in range(window, n - window):
        v1 = pts[i] - pts[i - window]
        v2 = pts[i + window] - pts[i]
        norm1 = np.linalg.norm(v1)
        norm2 = np.linalg.norm(v2)
        if norm1 > 1e-6 and norm2 > 1e-6:
            cos_a = np.clip(np.dot(v1, v2) / (norm1 * norm2), -1.0, 1.0)
            angles[i] = np.arccos(cos_a)

    corners = [0]
    for i in range(window, n - window):
        if angles[i] >= threshold_rad:
            local_max = np.max(angles[max(0, i - window) : min(n, i + window + 1)])
            if angles[i] == local_max and i not in corners:
                corners.append(i)

    if (n - 1) not in corners:
        corners.append(n - 1)
    return sorted(corners)


def fit_quadratic_bezier_closed_form(pts: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray, float, int]:
    n = len(pts)
    B0 = pts[0]
    B2 = pts[-1]

    if n <= 2:
        return B0, (B0 + B2) * 0.5, B2, 0.0, 0

    dists = np.linalg.norm(np.diff(pts, axis=0), axis=1)
    total_dist = np.sum(dists)
    if total_dist < 1e-7:
        return B0, B0.copy(), B2, 0.0, 0

    t = np.zeros(n, dtype=np.float64)
    t[1:] = np.cumsum(dists) / total_dist

    b = 2.0 * t * (1.0 - t)
    b2_sum = np.sum(b ** 2)

    if b2_sum < 1e-9:
        B1 = (B0 + B2) * 0.5
    else:
        R = pts - np.outer((1.0 - t) ** 2, B0) - np.outer(t ** 2, B2)
        B1 = np.sum(b[:, np.newaxis] * R, axis=0) / b2_sum

    fitted = np.outer((1.0 - t) ** 2, B0) + np.outer(2.0 * t * (1.0 - t), B1) + np.outer(t ** 2, B2)
    errors = np.linalg.norm(pts - fitted, axis=1)
    max_idx = int(np.argmax(errors))
    max_err = float(errors[max_idx])

    return B0, B1, B2, max_err, max_idx


def is_segment_colinear(p0: np.ndarray, p1: np.ndarray, p2: np.ndarray, tol: float = 0.6) -> bool:
    v = p2 - p0
    v_norm = np.linalg.norm(v)
    if v_norm < 1e-6:
        return bool(np.linalg.norm(p1 - p0) < tol)
    cross_2d = v[0] * (p1[1] - p0[1]) - v[1] * (p1[0] - p0[0])
    dist = abs(cross_2d) / v_norm
    return bool(dist < tol)


def fit_spline_recursive(pts: np.ndarray, epsilon: float = 1.5) -> List[Tuple[np.ndarray, np.ndarray, np.ndarray]]:
    if len(pts) < 2:
        return []
    if len(pts) == 2:
        return [(pts[0], (pts[0] + pts[1]) * 0.5, pts[1])]

    b0, b1, b2, max_err, max_idx = fit_quadratic_bezier_closed_form(pts)

    if max_err <= epsilon or max_idx == 0 or max_idx == len(pts) - 1:
        return [(b0, b1, b2)]

    left = fit_spline_recursive(pts[: max_idx + 1], epsilon)
    right = fit_spline_recursive(pts[max_idx:], epsilon)
    return left + right


def denoise_glyph_path(
    raw_commands: List[Any],
    epsilon: float = 1.5,
    angle_threshold_deg: float = 38.0,
    colinear_tol: float = 0.6,
) -> List[CommandType]:
    normalized = normalize_path_commands(raw_commands)
    subpaths: List[List[CommandType]] = []
    current_subpath: List[CommandType] = []

    for cmd in normalized:
        op = cmd[0]
        if op == "M" and current_subpath:
            subpaths.append(current_subpath)
            current_subpath = []
        current_subpath.append(cmd)
        if op == "Z":
            subpaths.append(current_subpath)
            current_subpath = []

    if current_subpath:
        subpaths.append(current_subpath)

    optimized_commands: List[CommandType] = []

    for sub in subpaths:
        pts = sample_subpath_dense(sub, step=4.0)
        if len(pts) < 3:
            optimized_commands.extend(sub)
            continue

        corners = detect_calligraphic_corners(pts, angle_threshold_deg=angle_threshold_deg)
        optimized_commands.append(["M", float(round(pts[0][0], 2)), float(round(pts[0][1], 2))])

        for c_idx in range(len(corners) - 1):
            seg_pts = pts[corners[c_idx] : corners[c_idx + 1] + 1]
            if len(seg_pts) < 2:
                continue

            curves = fit_spline_recursive(seg_pts, epsilon=epsilon)
            for b0, b1, b2 in curves:
                if is_segment_colinear(b0, b1, b2, tol=colinear_tol):
                    optimized_commands.append(["L", float(round(b2[0], 2)), float(round(b2[1], 2))])
                else:
                    optimized_commands.append([
                        "Q",
                        float(round(b1[0], 2)), float(round(b1[1], 2)),
                        float(round(b2[0], 2)), float(round(b2[1], 2)),
                    ])

        optimized_commands.append(["Z"])

    return optimized_commands


def denoise_archetype_task(task: Tuple[int, str, str, float, float, int, str]) -> Tuple[int, str, str, float, float, int, int, str]:
    """Tâche worker indépendante exécutée en parallèle par chaque cœur CPU."""
    arch_id, uid, text, w, h, num_contours, raw_path_json = task
    raw_cmds = json.loads(raw_path_json)
    denoised_cmds = denoise_glyph_path(raw_cmds, epsilon=1.5)
    num_pts = sum(1 for c in denoised_cmds if c[0] in ("L", "Q", "M"))
    return (
        arch_id, uid, text, w, h, num_contours, num_pts,
        json.dumps(denoised_cmds, separators=(",", ":"))
    )