"""Первое пересечение луча с двусторонними треугольниками в координатах SfM."""

import numpy as np

LEAF_SIZE = 8
BATCH_SIZE = 1024
EPS = 64 * np.finfo(np.float64).eps


def dot(a, b):
    return np.einsum("ij,ij->i", a, b)


def intersections(origins, directions, triangles):
    """Мёллер — Трумбор. Параметр t для X = O + tD, при промахе +∞."""
    a, b, c = triangles.transpose(1, 0, 2)
    ab, ac = b - a, c - a
    p = np.cross(directions, ac)
    det = dot(ab, p)
    mask = np.abs(det) > EPS * np.sqrt(dot(ab, ab) * dot(p, p))
    inv = np.divide(1.0, det, out=np.zeros_like(det), where=mask)
    delta = origins - a
    u = dot(delta, p) * inv
    q = np.cross(delta, ab)
    v = dot(directions, q) * inv
    t = dot(ac, q) * inv
    inside = (u >= -EPS) & (v >= -EPS) & (u + v <= 1 + EPS)
    return np.where(mask & inside & (t > 0), t, np.inf)


def intersects_box(origin, direction, lower, upper):
    parallel = direction == 0
    outside = parallel & ((origin < lower) | (origin > upper))
    divisor = np.where(parallel, 1, direction)
    a, b = (lower - origin) / divisor, (upper - origin) / divisor
    near = np.where(parallel, -np.inf, np.minimum(a, b)).max(axis=1)
    far = np.where(parallel, np.inf, np.maximum(a, b)).min(axis=1)
    return ~outside.any(axis=1) & (far >= np.maximum(0, near))


class RayIndex:
    """Иерархия ограничивающих параллелепипедов, общая для обеих камер."""

    def __init__(self, vertices, faces):
        triangles = np.asarray(vertices, dtype=np.float64)[faces]
        centers = triangles.mean(axis=1)
        # Сбалансированное дерево. Делим по самой длинной оси каждой группы.
        # Дополнение повторами граней не меняет минимум t.
        count = len(triangles)
        leaves = 1 << ((count - 1) // LEAF_SIZE).bit_length()
        order = (np.arange(leaves * LEAF_SIZE) % count)[None, :]
        while len(order) < leaves:
            positions = centers[order]
            axes = np.ptp(positions, axis=1).argmax(axis=1)
            values = np.take_along_axis(positions, axes[:, None, None], axis=2)[:, :, 0]
            partition = np.argpartition(values, order.shape[1] // 2, axis=1)
            order = np.take_along_axis(order, partition, axis=1).reshape(
                2 * len(order), -1
            )
        self.triangles = triangles[order]
        lower = self.triangles.min(axis=(1, 2))
        upper = self.triangles.max(axis=(1, 2))
        self.levels = [(lower, upper)]
        while len(lower) > 1:
            lower = np.minimum(lower[::2], lower[1::2])
            upper = np.maximum(upper[::2], upper[1::2])
            self.levels.append((lower, upper))

    def first_hit(self, origins, directions):
        """Возвращает минимальный положительный t, направления не нормируются."""
        nearest = np.full(len(origins), np.inf)
        for start in range(0, len(origins), BATCH_SIZE):
            rays = np.arange(start, min(start + BATCH_SIZE, len(origins)))
            nodes = np.zeros_like(rays)
            for level in reversed(range(len(self.levels))):
                lower, upper = self.levels[level]
                keep = intersects_box(
                    origins[rays], directions[rays], lower[nodes], upper[nodes]
                )
                nodes, rays = nodes[keep], rays[keep]
                if not len(rays):
                    break
                if level:
                    nodes = (nodes[:, None] * 2 + [0, 1]).ravel()
                    rays = np.repeat(rays, 2)
            if len(rays):
                candidates = self.triangles[nodes].reshape(-1, 3, 3)
                rays = np.repeat(rays, LEAF_SIZE)
                hits = intersections(origins[rays], directions[rays], candidates)
                np.minimum.at(nearest, rays, hits)
        return nearest
