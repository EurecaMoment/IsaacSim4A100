"""Manage the linear-to-display transform for the Tianshu color camera."""

import math

import numpy as np


LUMA = np.array([0.2126, 0.7152, 0.0722], np.float32)
METER_SIZE = 64
RIG_METER_SIZE = 48
RIG_METER_SPP = 4
RIG_METER_VIEWS = 3
RIG_METER_POLICY = "rig_highlights_v2"
LEGACY_METER_POLICY = "single_view_v1"
METER_SPP = 8
METER_BOUNCES = 32
METER_SEED = 42
CAMERA_CONTROLS = ("exposure", "exposure:time", "exposure:fStop", "exposure:iso", "exposure:responsivity")


def uses_scene_meter(prim):
    """Honor absolute USD controls and recognize cameras from older BenchForge compilations."""
    # A shutter, aperture, ISO or responsivity always defines an absolute setup.
    if any(prim.GetAttribute(name).HasAuthoredValueOpinion() for name in CAMERA_CONTROLS[1:]):
        return False
    mode = prim.GetAttribute("benchforge:exposureMode")
    if mode and mode.HasAuthoredValueOpinion():
        return mode.Get() == "sceneMeter"
    if prim.GetAttribute("exposure").HasAuthoredValueOpinion():
        return False
    parent = prim.GetParent()
    while parent and not parent.IsPseudoRoot():
        marker = parent.GetAttribute("benchforge:exposure")
        if marker and marker.HasAuthoredValueOpinion():
            return True
        parent = parent.GetParent()
    return False


def meter_samples(rgb, instances):
    """Summarize visible surface radiance for one low-resolution probe."""
    samples = rgb[instances > 0]
    if not np.isfinite(samples).all():
        raise ValueError("Nonfinite scene radiance in camera exposure probe")
    if not samples.size:
        return {"surface_samples": 0}
    positive = np.maximum(samples, 0)
    luminance = positive @ LUMA
    return {
        "surface_samples": len(samples),
        "median_luminance": float(np.median(luminance)),
        "all_channels_above_white_fraction": float((positive.min(axis=1) > 1).mean()),
        "highlight_peak_p90": float(np.quantile(positive.max(axis=1), 0.90)),
    }


def scene_meter(rgb, instances):
    """Recover the unchanged policy for older captures already in progress."""
    probe = meter_samples(rgb, instances)
    median = probe.get("median_luminance", 0)
    high = probe.get("all_channels_above_white_fraction", 0)
    return {**probe, "gain": min(1.0, 0.18 / median) if high >= 0.25 and median > 0 else 1.0}


def rig_meter(probes):
    """Fit one exposure to the bright tail and report the dimmest exposed median."""
    surfaces = [probe for probe in probes if probe["surface_samples"]]
    if not surfaces:
        return {"gain": 1.0, "surface_samples": 0}
    highlight = max(probe["highlight_peak_p90"] for probe in surfaces)
    # Map each probe's 90th percentile at or below the display shoulder.
    dim_median = min(probe["median_luminance"] for probe in surfaces)
    gain = 0.85 / highlight if highlight > 0.85 else 1.0
    return {"gain": gain,
            "surface_samples": sum(probe["surface_samples"] for probe in surfaces),
            "highlight_peak_p90": highlight, "dimmest_median_luminance": dim_median,
            "dimmest_exposed_median_luminance": dim_median * gain}


def probe_cameras(cameras):
    """Pick deterministic coverage over the authored camera order."""
    ordered = sorted(cameras)
    if len(ordered) <= RIG_METER_VIEWS:
        return tuple(ordered)
    return tuple(ordered[(i * (len(ordered) - 1)) // (RIG_METER_VIEWS - 1)]
                 for i in range(RIG_METER_VIEWS))


def display_rgb(radiance, gain, *, meter=None, measure_median=False):
    """Expose scene-linear RGB, roll off metered highlights, then encode sRGB exactly once."""
    if not math.isfinite(gain) or gain < 0 or not np.isfinite(radiance).all():
        raise ValueError("Camera exposure and radiance must be finite")
    linear = np.maximum(radiance, 0) * gain
    if not np.isfinite(linear).all():
        raise ValueError("Nonfinite camera response after exposure")
    over_white = float((linear.min(axis=2) > 1).mean())
    report = {"mode": "scene_meter" if meter is not None else "authored",
              "pre_display_all_channels_above_white_fraction": over_white,
              "linear_exposure_scale": gain}
    if measure_median:
        report["linear_luminance_median"] = float(np.median(linear @ LUMA))
    if meter is not None:
        report["meter"] = meter
        # A unit slope at the knee keeps diffuse contrast continuous. Scale
        # all channels together to preserve chromaticity in bright materials.
        knee = 0.85
        peak = linear.max(axis=2)
        excess = np.maximum(peak - knee, 0)
        shoulder = knee + (1 - knee) * (excess / (excess + (1 - knee)))
        linear *= (shoulder / np.maximum(peak, shoulder))[..., None]
    encoded = np.where(linear <= 0.0031308, 12.92 * linear, 1.055 * np.power(linear, 1 / 2.4) - 0.055)
    return np.rint(encoded.clip(0, 1) * 255).astype(np.uint8), report
