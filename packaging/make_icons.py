"""Make build/icons/iconshuffle.{ico,icns,png} from docs/assets/logo.png (needs Pillow)."""

from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "docs" / "assets"
out = ROOT / "build" / "icons"
out.mkdir(parents=True, exist_ok=True)
# The glass logo blurs below 128 px, and Windows shows the taskbar and title bar icons at
# 16-64 px depending on display scaling (48 px at 150 %). Those sizes come from the
# simplified drawing, the same one the editor shows (logo-small.svg rendered to
# logo-<size>.png); only 128 and 256 px use the glass logo.
SMALL = (16, 20, 24, 32, 40, 48, 64)
icon = Image.open(ASSETS / "logo.png").convert("RGBA")
small = [Image.open(ASSETS / f"logo-{s}.png").convert("RGBA") for s in SMALL]
icon.save(out / "iconshuffle.png")
icon.save(
    out / "iconshuffle.ico",
    sizes=[(s, s) for s in (*SMALL, 128, 256)],
    append_images=small,
)
icon.save(out / "iconshuffle.icns")
print(f"icons in {out}")
