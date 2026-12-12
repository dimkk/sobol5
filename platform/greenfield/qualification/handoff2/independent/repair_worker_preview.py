"""Re-render the frozen screenshot independently and canonicalize only its visible ephemeral player UUID."""
import io
import os
from pathlib import Path
import re
import subprocess
import tempfile

from repair_parity_bytes import BAD_INCREMENT, GOOD_INCREMENT, canonical, parse, png, require, sha

HERE = Path(__file__).resolve().parent
PLAYER = re.compile(r"[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}")


def raster(data):
    # Geometry and the complete decompressed stream are bounded before Pillow decodes them.
    from PIL import Image
    size = png(data)
    with Image.open(io.BytesIO(data)) as image:
        return size, image.convert("RGBA").tobytes()


def player_from_ocr(read):
    def status(scale):
        match = re.search(r"Player\s+(.+?)\s*\|\s*Players\s+0\s*\|\s*Hits\s+0", read(scale))
        require(match, "could not read the frozen worker preview identity from the original pixels")
        return match.group(1)

    player = re.sub("[^0-9a-f-]", "", status(3))
    if PLAYER.fullmatch(player):
        return player
    # At 3x OCR may confuse the digit 1 with a letter. Do not guess or
    # substitute characters. All three raw readings must agree before the
    # original complete raster and restoration checks can even run.
    alternatives = {status(scale) for scale in (4, 5, 6)}
    require(len(alternatives) == 1 and PLAYER.fullmatch(next(iter(alternatives))),
            "ambiguous player identity in the original worker preview")
    return alternatives.pop()


def player_hint(data, size):
    from PIL import Image
    with Image.open(io.BytesIO(data)) as image:
        strip = image.crop((0, 119, min(size[0], 850), min(size[1], 146)))

    def read(scale):
        result = io.BytesIO()
        strip.resize((strip.width * scale, strip.height * scale), Image.Resampling.LANCZOS).save(result, "PNG")
        return subprocess.check_output(["tesseract", "stdin", "stdout", "--psm", "7"], input=result.getvalue(),
                                       stderr=subprocess.DEVNULL, timeout=15).decode()

    return player_from_ocr(read)


def normalize(store, original, clean, rejected):
    require(clean.count(GOOD_INCREMENT) == 1 and BAD_INCREMENT not in clean and
            rejected == clean.replace(GOOD_INCREMENT, BAD_INCREMENT), "worker replay source differs from frozen signed artifact")
    size, pixels = raster(original)
    require(size[0] > 320 and size[1] > 145, "worker preview is too small to contain the full frozen status")
    player = player_hint(original, size)
    ui = Path(os.environ.get("SOBOL_PREVIEW_OWNER_UI", HERE.parents[1] / "owner-ui")).resolve()
    chrome = os.environ.get("SOBOL_PREVIEW_CHROMIUM")
    require(chrome and Path(chrome).is_file(), "independent Chromium replay executable is unavailable")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root/"fixture.mjs").write_bytes(rejected)
        (root/"input.json").write_bytes(canonical({"uuid":player,"width":size[0],"height":size[1],"sourceSha256":sha(rejected)}))
        result = subprocess.run(["node", HERE/"replay_worker_preview.mjs", root, ui, chrome],
                                capture_output=True, timeout=40)
        require(result.returncode == 0, "independent browser could not reproduce the frozen worker preview")
        audit = parse(result.stdout)
        require(audit["player"] == player and audit["canonicalPlayer"] == "00000000-0000-4000-8000-000000000001",
                "worker re-render used an unrelated identity")
        replay, normalized, restored = [(root/(name+".png")).read_bytes() for name in ("original", "normalized", "restored")]
    require(raster(replay) == (size, pixels) and replay == restored, "independent full raster differs from original worker capture")
    geometry, stable_pixels = raster(normalized)
    require(size == geometry and (pixels != stable_pixels or player == audit["canonicalPlayer"]),
            "identity normalization changed geometry or failed to rerender")
    for raw in (replay, normalized, restored):
        store.cache(raw)
    audit.update({"sourceSha256":sha(rejected),"originalSha256":sha(original),"replaySha256":sha(replay),
                  "restoredSha256":sha(restored),"normalizedSha256":sha(normalized),"originalRasterSha256":sha(pixels)})
    return {"viewport":list(size),"rgbaSha256":sha(stable_pixels)}, audit
