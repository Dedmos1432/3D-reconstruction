"""Минимальный фрагмент OBJ для проверки упаковки, без запуска реконструкции."""

import json
import struct
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import numpy as np
from PIL import Image

from app.reconstruction.export import pack_obj, to_gltf
from app.reconstruction.full import finish_model
from app.reconstruction.glb import _chunks, validate_glb
from app.reconstruction.models import PipelineError


def encode(doc, binary):
    data = json.dumps(doc).encode()
    data += b" " * (-len(data) % 4)
    header = struct.pack("<4sII", b"glTF", 2, 28 + len(data) + len(binary))
    return (
        header
        + struct.pack("<I4s", len(data), b"JSON")
        + data
        + struct.pack("<I4s", len(binary), b"BIN\0")
        + binary
    )


class GlbTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        Image.new("RGB", (4, 4), (50, 70, 90)).save(self.root / "test.png")
        (self.root / "test.mtl").write_text(
            "newmtl atlas\nKd 1 1 1\nmap_Kd test.png\n", encoding="ascii"
        )
        self.obj = self.root / "test.obj"
        self.obj.write_text(
            "mtllib test.mtl\nv 0 0 2\nv 2 0 2\nv 0 1 2\n"
            "vt 0 0\nvt 1 0\nvt 0 1\nusemtl atlas\nf 1/1 2/2 3/3\n",
            encoding="ascii",
        )
        self.camera = {"R": np.eye(3), "center": [2, 1, 0]}
        self.model = self.root / "check.glb"
        pack_obj(self.obj, self.model, self.camera, {})
        self.data = self.model.read_bytes()

    def reject(self, data):
        self.model.write_bytes(data)
        with self.assertRaises(PipelineError) as error:
            validate_glb(self.model)
        self.assertEqual(error.exception.error["code"], "invalid_glb")

    def test_obj_material_uv_geometry_and_relative_pose_survive(self):
        self.assertEqual(
            validate_glb(self.model),
            {
                "vertices": 3,
                "triangles": 1,
                "materials": 1,
                "textures": 1,
                "bytes": len(self.data),
            },
        )
        doc, binary = _chunks(self.data)
        primitive = doc["meshes"][0]["primitives"][0]
        for name, expected in [
            ("POSITION", [[-2, 1, -2], [0, 1, -2], [-2, 0, -2]]),
            ("TEXCOORD_0", [[0, 1], [1, 1], [0, 0]]),
        ]:
            accessor = doc["accessors"][primitive["attributes"][name]]
            view = doc["bufferViews"][accessor["bufferView"]]
            array = np.frombuffer(
                binary,
                dtype="<f4",
                count=np.size(expected),
                offset=view.get("byteOffset", 0),
            )
            np.testing.assert_allclose(array.reshape(3, -1), expected)
        rotation = to_gltf(self.camera)[:3, :3]
        self.assertAlmostEqual(np.linalg.det(rotation), 1.0)
        np.testing.assert_allclose(rotation.T @ rotation, np.eye(3))

    def test_rejects_bad_signature_version_size_chunk_type_and_json(self):
        for offset, value in [
            (0, b"bad!"),
            (4, b"\x01"),
            (8, bytes(4)),
            (16, b"bad!"),
            (20, b"!"),
        ]:
            with self.subTest(offset=offset):
                self.reject(
                    self.data[:offset] + value + self.data[offset + len(value) :]
                )
        self.reject(self.data[:-1])

    def test_rejects_external_missing_or_broken_resources_and_empty_mesh(self):
        for key, index, attr, value in [
            ("images", 0, "uri", "atlas.png"),
            ("buffers", 0, "uri", "scene.bin"),
            ("images", 0, "bufferView", 999),
            ("textures", 0, "source", -1),
            ("meshes", 0, "primitives", []),
            ("scenes", 0, "nodes", []),
            ("accessors", 0, "count", 999999),
            ("bufferViews", 0, "byteLength", 999999),
            ("materials", 0, "pbrMetallicRoughness", {}),
        ]:
            with self.subTest(key=key, attr=attr):
                doc, binary = _chunks(self.data)
                doc[key][index][attr] = value
                self.reject(encode(doc, binary))
        doc, binary = _chunks(self.data)
        view = doc["bufferViews"][doc["images"][0]["bufferView"]]
        broken = bytearray(binary)
        broken[view["byteOffset"]] = 0
        self.reject(encode(doc, broken))

    def test_rejects_invalid_indices_positions_and_uvs(self):
        doc, binary = _chunks(self.data)
        primitive = doc["meshes"][0]["primitives"][0]
        fields = primitive["attributes"] | {"indices": primitive["indices"]}
        for name, value in [
            ("indices", struct.pack("<I", 3)),
            ("indices", bytes(12)),
            ("POSITION", struct.pack("<f", float("nan"))),
            ("POSITION", bytes(36)),
            ("TEXCOORD_0", struct.pack("<f", float("inf"))),
            ("TEXCOORD_0", bytes(24)),
        ]:
            with self.subTest(name=name, value=value):
                data = bytearray(binary)
                accessor = doc["accessors"][fields[name]]
                offset = doc["bufferViews"][accessor["bufferView"]].get("byteOffset", 0)
                data[offset : offset + len(value)] = value
                self.reject(encode(doc, data))

    def test_no_usable_uv_is_not_a_success(self):
        self.obj.write_text(
            self.obj.read_text().replace("2/2 3/3", "2/1 3/1"), encoding="ascii"
        )
        with self.assertRaises(PipelineError) as error:
            pack_obj(self.obj, self.root / "output", self.camera, {})
        self.assertEqual(error.exception.error["code"], "no_textured_faces")

    def test_bad_package_does_not_publish_model(self):
        prefix = "app.reconstruction.full."
        tools = {
            k: k
            for k in (
                "InterfaceCOLMAP",
                "DensifyPointCloud",
                "ReconstructMesh",
                "TextureMesh",
            )
        }

        def corrupt(obj, path, camera, stats):
            path.write_bytes(b"partial")

        with (
            patch(prefix + "find_tools", return_value=tools),
            patch(prefix + "undistort"),
            patch(prefix + "execute"),
            patch(prefix + "check_depths"),
            patch(prefix + "check_atlases"),
            patch(prefix + "filter_dense"),
            patch(prefix + "filter_mesh"),
            patch(prefix + "pack_obj", side_effect=corrupt),
            self.assertRaises(PipelineError) as error,
        ):
            finish_model(self.root, {}, {"cameras": [self.camera]}, {})
        self.assertEqual(error.exception.error["code"], "invalid_glb")
        self.assertEqual((self.root / "stage.txt").read_text(), "validation")
        self.assertFalse((self.root / "model.glb").exists())
