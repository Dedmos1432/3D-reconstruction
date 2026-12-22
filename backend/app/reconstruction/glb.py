"""Проверка записанного статического GLB в профиле экспортера сервера."""

import hashlib
import json
import struct
from io import BytesIO
from pathlib import Path

import numpy as np
from PIL import Image

from .models import PipelineError
from .surface import textured_triangles, valid_triangles

MAX_MODEL_BYTES = 64 * 1024 * 1024
MAX_ATLAS_SIDE = 4096


def check_size(actual):
    if actual > MAX_MODEL_BYTES:
        raise PipelineError(
            "glb_too_large",
            f"Размер GLB — {actual} байт. Допустимо до {MAX_MODEL_BYTES} байт (64 МиБ).",
            "Уменьшите набор снимков и повторите построение.",
            actualBytes=actual,
            maxBytes=MAX_MODEL_BYTES,
        )


def check_atlas_size(width, height):
    if max(width, height) > MAX_ATLAS_SIDE:
        raise PipelineError(
            "atlas_too_large",
            f"Размер текстуры — {width} × {height}. Допустимо до {MAX_ATLAS_SIDE} × {MAX_ATLAS_SIDE} пикселей.",
            "Уменьшите набор снимков и повторите построение.",
            width=width,
            height=height,
            maxSide=MAX_ATLAS_SIDE,
        )


def _require(condition):
    if not condition:
        raise ValueError("Нарушена структура модели.")


def _item(items, index):
    _require(type(index) is int and 0 <= index < len(items))
    return items[index]


def _chunks(data: bytes):
    magic, version, length = struct.unpack_from("<4sII", data)
    _require(magic == b"glTF" and version == 2 and length == len(data))
    pos = 12
    parts = []
    for expected in (b"JSON", b"BIN\0"):
        size, tag = struct.unpack_from("<I4s", data, pos)
        pos += 8
        _require(
            tag == expected and size > 0 and size % 4 == 0 and pos + size <= length
        )
        parts.append(memoryview(data)[pos : pos + size])
        pos += size
    _require(pos == length)
    return json.loads(parts[0].tobytes().decode("utf-8")), parts[1]


def _read_resources(doc, binary):
    _require(doc["asset"]["version"] == "2.0" and not doc.get("extensionsRequired"))
    _require(not doc.get("extensionsUsed"))
    _require(len(doc["images"]) == len(doc["textures"]) == 1)
    _require(len(doc["buffers"]) == 1 and "uri" not in doc["buffers"][0])
    size = doc["buffers"][0]["byteLength"]
    _require(0 <= len(binary) - size <= 3)
    views = []
    for view in doc["bufferViews"]:
        offset, length = view.get("byteOffset", 0), view["byteLength"]
        _require(view["buffer"] == 0 and offset >= 0 and 0 < length <= size - offset)
        _require("byteStride" not in view and offset % 4 == 0)
        views.append(binary[offset : offset + length])

    for image in doc["images"]:
        _require("uri" not in image)
        encoded = _item(views, image["bufferView"])
        with Image.open(BytesIO(encoded), formats=["JPEG", "PNG"]) as texture:
            _require(Image.MIME[texture.format] == image["mimeType"])
            check_atlas_size(*texture.size)
            texture.load()
    for texture in doc["textures"]:
        _item(doc["images"], texture["source"])
    for material in doc["materials"]:
        pbr = material["pbrMetallicRoughness"]
        factor = pbr.get("baseColorFactor", [1, 1, 1, 1])
        _require(len(factor) == 4 and all(0 <= value <= 1 for value in factor))
        ref = pbr["baseColorTexture"]
        _require(ref.get("texCoord", 0) == 0)
        _item(doc["textures"], ref["index"])

    arrays = []
    for accessor in doc["accessors"]:
        view = _item(views, accessor["bufferView"])
        fields = {"VEC3": 3, "VEC2": 2, "SCALAR": 1}[accessor["type"]]
        dtype = {5126: "<f4", 5125: "<u4", 5123: "<u2", 5121: "u1"}[
            accessor["componentType"]
        ]
        count, offset = accessor["count"], accessor.get("byteOffset", 0)
        _require(type(count) is int and count > 0 and offset >= 0)
        _require("sparse" not in accessor and offset % np.dtype(dtype).itemsize == 0)
        array = np.frombuffer(view, dtype=dtype, count=count * fields, offset=offset)
        array = array.reshape(count, fields)
        _require(np.isfinite(array).all())
        arrays.append(array)
    return arrays


def _validate(data: bytes) -> dict:
    doc, binary = _chunks(data)
    arrays = _read_resources(doc, binary)
    scene = _item(doc["scenes"], doc["scene"])
    _require(scene["extras"]["scale"] == "relative")
    pending = list(scene["nodes"])
    reached = set()
    meshes = set()
    while pending:
        index = pending.pop()
        _require(index not in reached)
        reached.add(index)
        node = _item(doc["nodes"], index)
        # Наш экспорт уже применил единое жёсткое преобразование ко всем вершинам.
        _require(not {"matrix", "translation", "rotation", "scale"}.intersection(node))
        pending.extend(node.get("children", []))
        if "mesh" in node:
            _item(doc["meshes"], node["mesh"])
            meshes.add(node["mesh"])
    _require(meshes and len(meshes) == len(doc["meshes"]))

    vertices = triangles = 0
    for mesh in doc["meshes"]:
        _require(mesh["primitives"])
        for primitive in mesh["primitives"]:
            _require(primitive.get("mode", 4) == 4)
            _item(doc["materials"], primitive["material"])
            attributes = primitive["attributes"]
            xyz = _item(arrays, attributes["POSITION"])
            uv = _item(arrays, attributes["TEXCOORD_0"])
            indices = _item(arrays, primitive["indices"])
            _require(xyz.dtype.kind == uv.dtype.kind == "f")
            _require(len(xyz) >= 3 and xyz.shape[1] == 3 and uv.shape == (len(xyz), 2))
            _require(((0 <= uv) & (uv <= 1)).all())
            _require(indices.dtype.kind == "u" and indices.shape[1] == 1)
            _require(len(indices) >= 3 and len(indices) % 3 == 0)
            faces = indices.reshape(-1, 3)
            _require(valid_triangles(xyz, faces).all())
            _require(textured_triangles(uv, faces).all())
            position = doc["accessors"][attributes["POSITION"]]
            for key, bound in [("min", xyz.min(axis=0)), ("max", xyz.max(axis=0))]:
                _require(np.array_equal(np.asarray(position[key], dtype="<f4"), bound))
            vertices += len(xyz)
            triangles += len(faces)
    return {
        "vertices": vertices,
        "triangles": triangles,
        "textures": len(doc["images"]),
        "materials": len(doc["materials"]),
        "bytes": len(data),
    }


def validate_glb(path: Path, expected_sha256: str | None = None) -> dict:
    try:
        check_size(path.stat().st_size)
        with path.open("rb") as stream:
            data = stream.read(MAX_MODEL_BYTES + 1)
        check_size(len(data))
        if expected_sha256 is not None:
            _require(hashlib.sha256(data).hexdigest() == expected_sha256)
        return _validate(data)
    except (
        ValueError,
        TypeError,
        IndexError,
        KeyError,
        AttributeError,
        struct.error,
        OverflowError,
        OSError,
        SyntaxError,
        Image.DecompressionBombError,
    ) as exc:
        raise PipelineError(
            "invalid_glb",
            "Не удалось проверить геометрию или встроенные ресурсы GLB.",
            "Проверьте свободное место и повторите построение.",
        ) from exc
