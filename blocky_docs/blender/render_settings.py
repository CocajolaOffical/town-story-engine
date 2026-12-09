"""Render settings (runs inside Blender): EEVEE quality levels, colour management, output format.

    apply(quality, res, fps)    quality: "preview" | "final" (values from the config's render section)

Works on Blender 4.2+ (EEVEE "Next") and 5.x; settings that a version lacks are skipped.
"""
import bpy


def _set(obj, attr, val):
    if hasattr(obj, attr):
        try:
            setattr(obj, attr, val)
        except Exception:
            pass


def apply(quality="preview", res=(1280, 720), fps=24, samples=None, motion_blur=None):
    sc = bpy.context.scene
    r = sc.render
    r.engine = "BLENDER_EEVEE_NEXT" if "BLENDER_EEVEE_NEXT" in [e.identifier for e in
                                                                 r.bl_rna.properties["engine"].enum_items] else "BLENDER_EEVEE"
    r.resolution_x, r.resolution_y = res
    r.resolution_percentage = 100
    r.fps = fps
    r.fps_base = 1.0
    r.image_settings.file_format = "PNG"
    r.image_settings.color_mode = "RGB"
    _set(r.image_settings, "compression", 30)
    r.film_transparent = False
    e = sc.eevee
    final = quality == "final"
    _set(e, "taa_render_samples", samples or (32 if final else 8))
    _set(e, "use_shadows", True)
    _set(e, "shadow_ray_count", 2 if final else 1)
    _set(e, "shadow_step_count", 6 if final else 3)
    _set(e, "shadow_resolution_scale", 1.0 if final else 0.5)
    _set(e, "use_raytracing", final)          # previews: measured 40% faster with no visible change at 720p
    _set(e, "ray_tracing_method", "SCREEN")
    _set(e, "use_fast_gi", True)
    _set(e, "fast_gi_method", "GLOBAL_ILLUMINATION")
    _set(e, "horizon_quality", 0.5 if final else 0.25)
    _set(e, "use_gtao", True)
    mb = final if motion_blur is None else motion_blur
    _set(r, "use_motion_blur", mb)
    _set(e, "use_motion_blur", mb)
    _set(e, "volumetric_tile_size", "8")
    sc.view_settings.view_transform = "AgX"
    _set(sc.view_settings, "look", "AgX - Medium High Contrast")
    sc.display_settings.display_device = "sRGB"
    r.use_persistent_data = True
    return {"engine": r.engine, "res": list(res), "fps": fps, "samples": e.taa_render_samples}


def apply_cycles(res=(1280, 720), fps=24, samples=32, device="CPU"):
    """Cycles, for the benchmark (EEVEE is the default engine). device: CPU or GPU (Metal/OptiX/CUDA/HIP)."""
    sc = bpy.context.scene
    r = sc.render
    r.engine = "CYCLES"
    r.resolution_x, r.resolution_y = res
    r.resolution_percentage = 100
    r.fps = fps
    r.image_settings.file_format = "PNG"
    c = sc.cycles
    c.samples = samples
    _set(c, "use_denoising", True)
    _set(c, "use_adaptive_sampling", True)
    used = "CPU"
    if device == "GPU":
        prefs = bpy.context.preferences.addons["cycles"].preferences
        for t in ("METAL", "OPTIX", "CUDA", "HIP", "ONEAPI"):
            try:
                prefs.compute_device_type = t
                prefs.get_devices()
                gpus = [d for d in prefs.devices if d.type == t]
                if gpus:
                    for d in prefs.devices:
                        d.use = d.type == t
                    c.device = "GPU"
                    used = t
                    break
            except Exception:
                continue
    if used == "CPU":
        c.device = "CPU"
    sc.view_settings.view_transform = "AgX"
    return {"engine": "CYCLES", "device": used, "res": list(res), "samples": samples}
