from collections.abc import Iterable

import cv2
import numpy as np

from .models import PipelineError, RunConfig


def symmetric_errors(f: np.ndarray, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Большая из двух дистанций до эпиполярных прямых в рабочих пикселях."""
    x = np.column_stack((a, np.ones(len(a))))
    y = np.column_stack((b, np.ones(len(b))))
    lines_b = x @ f.T
    lines_a = y @ f
    numerator = np.abs(np.sum(y * lines_b, axis=1))
    denominator = np.minimum(
        np.linalg.norm(lines_a[:, :2], axis=1),
        np.linalg.norm(lines_b[:, :2], axis=1),
    )
    errors = np.full(len(a), np.inf)
    np.divide(numerator, denominator, out=errors, where=denominator > 0)
    return errors


def verify(a: np.ndarray, b: np.ndarray, matches: np.ndarray, config: RunConfig):
    if len(matches) < 8:
        return None, matches[:0]
    first = a[matches[:, 0]]
    second = b[matches[:, 1]]
    # USAC_DEFAULT — устойчивое оценивание RANSAC. Маска оптимизатора
    # не заменяет проверку расстояния на каждом из двух изображений.
    f, _ = cv2.findFundamentalMat(
        first, second, cv2.USAC_DEFAULT, config.geometry_error_px, 0.999, 10000
    )
    if f is None or f.shape != (3, 3) or not np.isfinite(f).all():
        return None, matches[:0]
    errors = symmetric_errors(f, first, second)
    return f, matches[errors <= config.geometry_error_px]


def homography(a, b, matches, threshold):
    """Диагностика плоской сцены. H не создаёт ребро и не доказывает параллакс."""
    if len(matches) < 4:
        return None
    matrix, mask = cv2.findHomography(
        a[matches[:, 0]],
        b[matches[:, 1]],
        cv2.RANSAC,
        threshold,
        maxIters=10000,
        confidence=0.999,
    )
    if matrix is None or mask is None or not np.isfinite(matrix).all():
        return None
    return {"matrix": matrix.tolist(), "inliers": int(np.count_nonzero(mask))}


def components(vertices: Iterable, edges: Iterable) -> tuple[list, list]:
    graph = {v: set() for v in vertices}
    for a, b in edges:
        graph[a].add(b)
        graph[b].add(a)
    isolated = [v for v, neighbors in graph.items() if not neighbors]
    visited = set(isolated)
    groups = []
    for vertex in graph:
        if vertex in visited:
            continue
        stack = [vertex]
        group = set()
        while stack:
            v = stack.pop()
            if v in group:
                continue
            group.add(v)
            stack.extend(graph[v] - group)
        visited.update(group)
        groups.append(sorted(group))
    return isolated, groups


def require_scene(images: list[dict], groups: list[list[str]]) -> list[str]:
    if len(groups) == 1 and len(groups[0]) >= 3:
        return groups[0]
    names = {im["id"]: im["name"] for im in images}
    parts = [[names[i] for i in group] for group in groups]
    message = "Недостаточно связанных снимков для одной сцены."
    if len(groups) == 1:
        message += " Связаны только " + ", ".join(parts[0]) + "."
    elif len(groups) > 1:
        message = "Обнаружены раздельные группы снимков. " + " · ".join(
            ", ".join(part) for part in parts
        )
    raise PipelineError(
        "insufficient_connectivity",
        message,
        "Доснимите переход между ракурсами с перекрытием и общими деталями.",
        components=groups,
        filenames=parts,
    )
