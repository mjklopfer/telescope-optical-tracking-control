"""Build and install named Raspberry Pi ALSC profiles outside the dashboard."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from flat_field_profiles import read_profile, sensor_directory


def publish(manifest, destination):
    meta, _ = read_profile(manifest)
    destination.mkdir(parents=True, exist_ok=True)
    # Publish the immutable LUT first; readers can always finish loading the old manifest.
    for source, name in ((manifest.with_name(meta["file"]), meta["file"]),
                         (manifest, meta["id"] + ".profile.json")):
        with tempfile.NamedTemporaryFile(dir=destination, delete=False) as tmp:
            tmp.write(source.read_bytes())
        try:
            os.replace(tmp.name, destination / name)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    return destination / (meta["id"] + ".profile.json")


def build(args):
    if not any(args.input.glob("alsc_*k_*.dng")):
        raise ValueError("Expected raw files named alsc_<kelvin>k_<number>.dng")
    with tempfile.TemporaryDirectory() as scratch:
        work = Path(scratch)
        tuning = work / "calibrated.json"
        shutil.copyfile(args.stock, tuning)
        subprocess.run([sys.executable, "-m", "ctt", "--alsc-only", "-i", str(args.input.resolve()),
                        "--update", str(tuning), "-o", str(work)], check=True, cwd=work)
        payload = tuning.read_bytes()
        digest = hashlib.sha256(payload).hexdigest()
        fitted = json.loads(payload)
        # CTT can finish without fitting an image. Check its recorded inputs.
        report = next(work.glob("*_metrics.json"), None)
        if report is None:
            raise ValueError("Missing CTT metrics; check the input filenames and raw metadata")
        metrics = json.loads(report.read_text())
        if metrics.get("counts", {}).get("alsc", 0) < 1 or not metrics.get("alsc", {}).get("residuals"):
            raise ValueError("CTT did not report an ALSC fit")
        name = digest + ".tuning.json"
        tuning.rename(work / name)
        meta = dict(version=1, id=args.id, name=args.name, sensor_id=args.sensor_id,
                    model=args.model, target=fitted["target"], file=name, sha256=digest)
        manifest = work / "output.profile.json"
        manifest.write_text(json.dumps(meta, indent=2), encoding="utf-8")
        return publish(manifest, args.output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    make = commands.add_parser("build", help="fit ALSC from raw DNGs using rpi-ctt")
    for field in ("input", "stock", "output"):
        make.add_argument("--" + field, type=Path, required=True)
    for field in ("id", "name", "sensor-id", "model"):
        make.add_argument("--" + field, required=True)
    install = commands.add_parser("install", help="install a validated package for its sensor")
    install.add_argument("manifest", type=Path)
    install.add_argument("--data-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.action == "build":
            print(build(args))
        else:
            meta, _ = read_profile(args.manifest)
            print(publish(args.manifest, sensor_directory(args.data_dir / "flat-fields", meta["sensor_id"])))
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"Flat-field {args.action} failed: {exc}\n")


if __name__ == "__main__":
    main()
