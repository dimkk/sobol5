"""Replay two real frozen preview captures and check that a one-pixel change cannot pass."""
import argparse
import io
from pathlib import Path

from PIL import Image
from repair_parity_bytes import BAD_INCREMENT, GOOD_INCREMENT, Originals, canonical, require, sha
from repair_worker_preview import normalize


def check(samples, clean, out):
    rejected = clean.replace(GOOD_INCREMENT, BAD_INCREMENT)
    store = Originals("external-calibration", out, out)
    controls, results = [], []
    for sample in samples:
        original = sample.read_bytes()
        results.append(normalize(store, original, clean, rejected))
        for label, point in (("canvas", (17,40)), ("outside-canvas", (600,400))):
            with Image.open(io.BytesIO(original)) as image:
                altered = image.convert("RGB")
            red, green, blue = altered.getpixel(point)
            altered.putpixel(point, (red ^ 1, green, blue))
            buf = io.BytesIO()
            altered.save(buf, "PNG")
            try:
                normalize(store, buf.getvalue(), clean, rejected)
            except ValueError as exc:
                require("full raster differs" in str(exc), str(exc))
                controls.append({"original":sha(original),"mutation":label,"altered":sha(buf.getvalue()),"reason":str(exc)})
            else:
                raise ValueError("one-pixel change accepted")
        try:
            normalize(store, original, clean, rejected + b"\n")
        except ValueError as exc:
            require("source differs" in str(exc), str(exc))
            controls.append({"original":sha(original),"mutation":"changed-source","reason":str(exc)})
        else:
            raise ValueError("different fixture bytes accepted")
    require(len(results) == 2 and results[0][0] == results[1][0] and
            results[0][1]["originalSha256"] != results[1][1]["originalSha256"], "independent preview parity differs")
    (out/"controls.json").write_bytes(canonical({"scope":"external-preview-calibration","samples":results,"rejected":controls})+b"\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--captures", nargs=2, type=Path, required=True)
    parser.add_argument("--clean", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    check(args.captures, args.clean.read_bytes(), args.output)
