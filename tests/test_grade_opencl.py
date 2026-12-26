"""Correctness and fallback tests for the optional OpenCL colour grade.

No GPU is required: CPU-reference and fallback tests always run; GPU numerical
and threaded I/O tests are skipped when OpenCV has no usable OpenCL device.
"""
import contextlib
import inspect
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bounce" / "tools"))
import grade  # noqa: E402
import grade_opencl  # noqa: E402

OCL_OK, OCL_DETAIL = grade_opencl.opencl_available()


def fixture(h, w, seed=0):
    """Smooth colour gradients, clipped primaries, green foliage and fine noise."""
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    rgb = np.stack((x / max(1, w - 1) * 255, y / max(1, h - 1) * 255,
                    (1 - x / max(1, w - 1)) * 127 + y / max(1, h - 1) * 128), axis=-1).astype(np.uint8)
    bgr = np.ascontiguousarray(rgb[..., ::-1])
    bgr[:h // 5, :w // 4] = (255, 255, 255)
    bgr[h // 3:h // 2, :w // 3] = (0, 0, 0)
    bgr[h // 2:h * 3 // 4, w // 2:w * 3 // 4] = np.random.default_rng(seed).integers(
        0, 256, (h * 3 // 4 - h // 2, w * 3 // 4 - w // 2, 3), dtype=np.uint8)
    for k, color in enumerate(((0, 0, 255), (0, 255, 0), (255, 0, 0), (0, 255, 255))):
        left = max(0, w - 24 - 8 * k)
        bgr[2:min(20, h), left:min(w, left + 6)] = color
    return bgr


def cpu_bgr(bgr, preset):
    rgb = bgr[..., ::-1].astype(np.float32) / 255
    out = grade.grade(rgb, grade.PRESETS[preset])
    return (out[..., ::-1] * 255 + 0.5).astype(np.uint8)


class GradeFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.inputs = []
        for i, (h, w) in enumerate(((120, 200), (96, 173), (137, 161))):
            src = self.dir / ("in_%d.png" % i)
            self.assertTrue(cv2.imwrite(str(src), fixture(h, w, seed=i)))
            self.inputs.append(src)

    def pairs(self, sub):
        out = self.dir / sub
        out.mkdir()
        return [(str(s), str(out / s.name)) for s in self.inputs], out

    def assert_matches_reference(self, pairs, preset="vivid"):
        for src, dst in pairs:
            got = cv2.imread(dst, cv2.IMREAD_UNCHANGED)
            want = cpu_bgr(cv2.imread(src, cv2.IMREAD_COLOR), preset)
            self.assertIsNotNone(got, dst)
            self.assertEqual(got.shape, want.shape)
            self.assertEqual(got.dtype, want.dtype)
            diff = np.abs(got.astype(np.int16) - want.astype(np.int16))
            self.assertLessEqual(int(diff.max()), 1)
            self.assertLess(float(diff.mean()), 0.02)


class CpuAndFallbackTests(GradeFixture):
    def test_cpu_is_default_api(self):
        self.assertEqual(inspect.signature(grade.grade_files).parameters["backend"].default, "cpu")
        pairs, _ = self.pairs("default")
        grade.grade_files(pairs, jobs=2)             # deliberately no backend argument
        self.assert_matches_reference(pairs)

    def test_auto_falls_back_when_opencl_missing(self):
        pairs, out = self.pairs("no_opencl")
        with mock.patch.object(grade_opencl, "opencl_available", return_value=(False, "unit-test: no device")):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                grade.grade_files(pairs, jobs=2, backend="auto")
        self.assertIn("using CPU", buf.getvalue())
        self.assertEqual(len(list(out.glob("*.png"))), len(pairs))
        self.assert_matches_reference(pairs)

    def test_auto_falls_back_after_runtime_opencl_error(self):
        pairs, out = self.pairs("runtime_fallback")
        def broken(*args, **kwargs):
            raise cv2.error("unit-test simulated OpenCL failure")
        with mock.patch.object(grade_opencl, "opencl_available", return_value=(True, "unit-test device")), \
                mock.patch.object(grade_opencl, "grade_one_gpu", side_effect=broken):
            grade.grade_files(pairs, jobs=2, backend="auto")
        self.assertEqual(len(list(out.glob("*.png"))), len(pairs))
        self.assert_matches_reference(pairs)

    def test_explicit_opencl_missing_is_clear_error(self):
        pairs, _ = self.pairs("missing")
        with mock.patch.object(grade_opencl, "opencl_available", return_value=(False, "unit-test: no device")):
            with self.assertRaisesRegex(RuntimeError, "unavailable.*unit-test"):
                grade.grade_files(pairs, jobs=1, backend="opencl")

    def test_unknown_backend_rejected(self):
        with self.assertRaises(ValueError):
            grade.grade_files([], backend="metal")


@unittest.skipUnless(OCL_OK, "OpenCL not available: %s" % OCL_DETAIL)
class OpenClTests(GradeFixture):
    def test_both_presets_match_cpu_reference(self):
        for preset in ("vivid", "vivid_v1"):
            pairs, _ = self.pairs("gpu_" + preset)
            grade.grade_files(pairs, preset=preset, jobs=2, backend="opencl")
            self.assert_matches_reference(pairs, preset)

    def test_parallel_mixed_sizes_auto(self):
        pairs, out = self.pairs("gpu_threads")
        grade.grade_files(pairs, jobs=3, backend="auto")
        self.assertEqual(len(list(out.glob("*.png"))), len(pairs))
        self.assert_matches_reference(pairs)

    def test_direct_function_rejects_non_uint8(self):
        with self.assertRaises(ValueError):
            grade_opencl.grade_bgr_gpu(np.zeros((8, 8, 3), np.float32), grade.PRESETS["vivid"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
