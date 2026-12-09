"""Portable Raspberry Pi flat-field profiles, shared by the dashboard and offline tool."""

import hashlib
import json
import math
from pathlib import Path
import re


def sensor_directory(root, sensor_id):
    return Path(root) / hashlib.sha256(sensor_id.encode()).hexdigest()


def read_profile(manifest):
    meta = json.loads(manifest.read_text(encoding="utf-8"))
    for key in ("id", "name", "sensor_id", "model"):
        if not isinstance(meta[key], str) or not meta[key].strip():
            raise ValueError(f"Missing {key} in {manifest}")
    if (meta.get("version") != 1 or meta["id"] in ("off", "base")
            or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,79}", meta["id"])):
        raise ValueError("Invalid flat-field profile version or ID")
    digest = meta["sha256"]
    if not re.fullmatch(r"[a-f0-9]{64}", digest) or meta["file"] != digest + ".tuning.json":
        raise ValueError("Invalid flat-field tuning filename or SHA-256")
    payload = manifest.with_name(meta["file"]).read_bytes()
    if hashlib.sha256(payload).hexdigest() != digest:
        raise ValueError("Flat-field tuning checksum mismatch")
    tuning = json.loads(payload)
    target = tuning["target"]
    grid = {"pisp": 1024, "vc4": 192}.get(target)
    if grid is None or target != meta["target"]:
        raise ValueError("Flat-field tuning and manifest must specify the same supported ISP")
    block = next((item["rpi.alsc"] for item in tuning["algorithms"] if "rpi.alsc" in item), {})
    for channel in ("calibrations_Cr", "calibrations_Cb"):
        if not block.get(channel):
            raise ValueError(f"Missing {channel}")
        for row in block[channel]:
            if (not row["ct"] > 0 or len(row["table"]) != grid
                    or not all(math.isfinite(x) and x > 0 for x in row["table"])):
                raise ValueError(f"Invalid {target} table in {channel}")
    return meta, block


def camera_profiles(root, sensor_id, model, target):
    profiles = {}
    for manifest in sorted(sensor_directory(root, sensor_id).glob("*.profile.json")):
        try:
            meta, block = read_profile(manifest)
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            continue
        if (meta["sensor_id"], meta["model"], meta["target"]) == (sensor_id, model, target):
            profiles[meta["id"]] = (meta["name"], block)
    return profiles
