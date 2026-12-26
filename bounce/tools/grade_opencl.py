"""OpenCL (GPU) implementation of the vivid colour grades in grade.py.

OpenCV UMat keeps the float32 image maths on the active OpenCL device.  PNG
decode/encode stays on the CPU, because the rest of the pipeline exchanges PNG
files.  grade.py keeps its NumPy implementation as the reference/default and
uses this module only when requested.

The arithmetic follows grade.grade() operation by operation (same luminance
weights, clarity sigma, curves, vibrance, green handling and warmth).  Float32
rounding can differ by one 8-bit level from the CPU path.
"""
import threading

import cv2
import numpy as np

_WR, _WG, _WB = 0.2126, 0.7152, 0.0722
_thread_state = threading.local()


def opencl_available():
    """Return (usable, detail). Does not raise when OpenCL is absent/broken."""
    try:
        if not cv2.ocl.haveOpenCL():
            return False, "OpenCL is not available in this OpenCV build or driver"
        if not cv2.ocl.useOpenCL():
            cv2.ocl.setUseOpenCL(True)
        if not cv2.ocl.useOpenCL():
            return False, "OpenCL could not be enabled in OpenCV"
        dev = cv2.ocl.Device_getDefault()
        if dev is None:
            return False, "OpenCV found no default OpenCL device"
        return True, "%s %s" % (dev.vendorName(), dev.name())
    except Exception as exc:                     # old/misconfigured OpenCV/OpenCL runtime
        return False, str(exc) or exc.__class__.__name__


def _constants(h, w):
    """Per-thread read-only UMat constants for this frame size."""
    shape = (h, w)
    if getattr(_thread_state, "shape", None) != shape:
        zeros, ones, threes = np.zeros(shape, np.float32), np.ones(shape, np.float32), np.full(shape, 3.0, np.float32)
        _thread_state.shape = shape
        _thread_state.constants = (cv2.UMat(zeros), cv2.UMat(ones), cv2.UMat(threes))
    return _thread_state.constants


def _scalar(x):
    return float(x) if isinstance(x, np.generic) else x


def _mul(a, b):
    return cv2.multiply(_scalar(a), _scalar(b), dtype=cv2.CV_32F)


def _add(a, b):
    return cv2.add(_scalar(a), _scalar(b), dtype=cv2.CV_32F)


def _sub(a, b):
    return cv2.subtract(_scalar(a), _scalar(b), dtype=cv2.CV_32F)


def _div(a, b):
    return cv2.divide(_scalar(a), _scalar(b), dtype=cv2.CV_32F)


def _clip(mat, zero, one):
    return cv2.min(cv2.max(mat, zero), one)


def grade_bgr_gpu(bgr, p):
    """Return graded BGR uint8 HxWx3. ``p`` is a preset dict from grade.PRESETS.

    All colour maths runs on OpenCV's UMat/OpenCL path.  The final float->uint8
    conversion downloads three channels and uses the same +0.5 rounding as the
    CPU implementation.
    """
    if bgr is None:
        raise ValueError("image could not be read")
    if bgr.dtype != np.uint8 or bgr.ndim != 3 or bgr.shape[2] != 3:
        raise ValueError("expected uint8 HxWx3 BGR image, got %s %s" % (bgr.dtype, bgr.shape))
    h, w = bgr.shape[:2]
    zero, one, three = _constants(h, w)

    # Original: cv2.imread BGR uint8 -> RGB float32 [0, 1].
    rgb = cv2.cvtColor(cv2.UMat(bgr), cv2.COLOR_BGR2RGB)
    rgb_f = cv2.multiply(rgb, 1.0 / 255.0, dtype=cv2.CV_32F)
    r, g, b = cv2.split(rgb_f)

    # 1. luminance local contrast ("clarity").
    lum = cv2.addWeighted(cv2.addWeighted(r, _WR, g, _WG, 0.0, dtype=cv2.CV_32F),
                          1.0, b, _WB, 0.0, dtype=cv2.CV_32F)
    sigma = p["clarity_sigma"] * w
    blur = cv2.GaussianBlur(lum, (0, 0), sigma)
    edge = cv2.absdiff(_add(lum, lum), one)
    detail = cv2.multiply(_sub(lum, blur), _sub(one, edge), scale=p["clarity"], dtype=cv2.CV_32F)
    sharp_l = _clip(_add(lum, detail), zero, one)
    eps = 1e-4
    gain = _div(_add(sharp_l, eps), _add(lum, eps))
    r, g, b = _mul(r, gain), _mul(g, gain), _mul(b, gain)

    # 2. contrast S-curve, deeper black, gamma lift (all float32).
    def tone(ch):
        curve = _mul(_mul(ch, ch), _sub(three, _add(ch, ch)))
        ch = cv2.addWeighted(ch, 1.0 - p["contrast"], curve, p["contrast"], 0.0, dtype=cv2.CV_32F)
        ch = cv2.multiply(_sub(ch, p["black"]), 1.0 / (1.0 - p["black"]), dtype=cv2.CV_32F)
        ch = _clip(ch, zero, one)
        gamma = p.get("gamma", 1.0)
        return ch if gamma == 1.0 else cv2.pow(ch, gamma)

    r, g, b = tone(r), tone(g), tone(b)

    # 3. vibrance/saturation, using the luminance from before the boost.
    lum = cv2.addWeighted(cv2.addWeighted(r, _WR, g, _WG, 0.0, dtype=cv2.CV_32F),
                          1.0, b, _WB, 0.0, dtype=cv2.CV_32F)
    mx = cv2.max(cv2.max(r, g), b)
    mn = cv2.min(cv2.min(r, g), b)
    sat = _div(_sub(mx, mn), _add(mx, eps))
    green = _clip(cv2.multiply(_sub(g, cv2.max(r, b)), 4.0, dtype=cv2.CV_32F), zero, one)
    vib_term = _add(one, cv2.multiply(_mul(sat, _sub(one, sat)), 4.0 * p["vibrance"], dtype=cv2.CV_32F))
    k = _sub(cv2.multiply(vib_term, p["sat"], dtype=cv2.CV_32F),
             cv2.multiply(green, p["green_damp"], dtype=cv2.CV_32F))
    r = _add(lum, _mul(_sub(r, lum), k))
    g = _add(lum, _mul(_sub(g, lum), k))
    b = _add(lum, _mul(_sub(b, lum), k))

    # 4. warm non-sky colours and cool deep shadows; R updates before the sky mask.
    r = _add(r, cv2.multiply(_mul(green, g), p["green_warm"], dtype=cv2.CV_32F))
    sky = _clip(cv2.multiply(_sub(b, cv2.max(r, g)), 5.0, dtype=cv2.CV_32F), zero, one)
    lum_mask = _clip(_add(lum, lum), zero, one)
    warmth = cv2.multiply(_mul(_sub(one, sky), lum_mask), p["warm"], dtype=cv2.CV_32F)
    r = _mul(r, _add(one, warmth))
    b = _mul(b, _sub(one, warmth))
    shadow_cool = p.get("shadow_cool", 0.0)
    if shadow_cool:
        shadow = _clip(cv2.multiply(_sub(one, cv2.multiply(lum, 3.0, dtype=cv2.CV_32F)),
                                    shadow_cool, dtype=cv2.CV_32F), zero, one)
        b = _add(b, shadow)

    r, g, b = _clip(r, zero, one).get(), _clip(g, zero, one).get(), _clip(b, zero, one).get()
    out = np.empty((h, w, 3), dtype=np.uint8)
    out[..., 0] = (b * np.float32(255.0) + np.float32(0.5)).astype(np.uint8)
    out[..., 1] = (g * np.float32(255.0) + np.float32(0.5)).astype(np.uint8)
    out[..., 2] = (r * np.float32(255.0) + np.float32(0.5)).astype(np.uint8)
    return out


def grade_one_gpu(src, dst, preset):
    """Read ``src`` as BGR, grade with preset parameters, write ``dst`` as PNG."""
    bgr = cv2.imread(src, cv2.IMREAD_COLOR)
    cv2.imwrite(dst, grade_bgr_gpu(bgr, preset))
