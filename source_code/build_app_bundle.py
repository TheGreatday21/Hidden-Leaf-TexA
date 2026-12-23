#!/usr/bin/env python3
"""Build the native macOS 'TexA.app' bundle (displayed as TẽxA) and custom .icns icon."""

from __future__ import annotations

import os
import plistlib
import shutil
import stat
import struct
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

PROJECT_DIR = Path(__file__).resolve().parent
WORKSPACE_DIR = PROJECT_DIR.parent
APP_BUNDLE = WORKSPACE_DIR / "TexA.app"

ICONSET_SPECS: tuple[tuple[str, int, bytes], ...] = (
    ("icon_16x16.png", 16, b"icp4"),
    ("icon_16x16@2x.png", 32, b"ic11"),
    ("icon_32x32.png", 32, b"icp5"),
    ("icon_32x32@2x.png", 64, b"ic12"),
    ("icon_128x128.png", 128, b"ic07"),
    ("icon_128x128@2x.png", 256, b"ic13"),
    ("icon_256x256.png", 256, b"ic08"),
    ("icon_256x256@2x.png", 512, b"ic14"),
    ("icon_512x512.png", 512, b"ic09"),
    ("icon_512x512@2x.png", 1024, b"ic10"),
)

SERIF_FONT_CANDIDATES: tuple[str, ...] = (
    "/System/Library/Fonts/Supplemental/Georgia Bold.ttf",
    "/System/Library/Fonts/Supplemental/Times New Roman Bold.ttf",
    "/System/Library/Fonts/NewYork.ttf",
    "/System/Library/Fonts/Times.ttc",
)

LAUNCHER_SCRIPT = """#!/bin/bash
set -euo pipefail

export PATH="/Library/TeX/texbin:/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:${PATH:-}"
export LANG="en_US.UTF-8"
export LC_ALL="en_US.UTF-8"
unset PYTHONHOME || true
unset PYTHONPATH || true

APP_ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"
APP_DIR="$APP_ROOT/source_code"
VENV_DIR="$APP_DIR/.venv"
VENV_PY="$VENV_DIR/bin/python"
MAIN_PY="$APP_DIR/main.py"

show_error() {
    /usr/bin/osascript -e "display alert \\"TẽxA\\" message \\"$1\\" as critical" >/dev/null 2>&1 || true
}

if [ ! -f "$MAIN_PY" ]; then
    show_error "Could not locate application source at $MAIN_PY."
    exit 1
fi

if [ ! -x "$VENV_PY" ]; then
    SYS_PY=""
    for candidate in /usr/local/bin/python3 /opt/homebrew/bin/python3.12 /opt/homebrew/bin/python3; do
        if [ -x "$candidate" ] && "$candidate" -c "import PySide6.QtPdf, PySide6.QtPdfWidgets, PIL" >/dev/null 2>&1; then
            SYS_PY="$candidate"
            break
        fi
    done

    if [ -z "$SYS_PY" ]; then
        show_error "No Python 3 installation with PySide6 (QtPdf) and Pillow was found."
        exit 1
    fi

    if ! "$SYS_PY" -m venv --system-site-packages "$VENV_DIR"; then
        show_error "Failed to initialize the Python environment in $VENV_DIR."
        exit 1
    fi
fi

export VIRTUAL_ENV="$VENV_DIR"
export PATH="$VENV_DIR/bin:$PATH"
cd "$APP_DIR"
if [ "$(/usr/sbin/sysctl -n hw.optional.arm64 2>/dev/null || echo 0)" = "1" ]; then
    exec /usr/bin/arch -arm64 "$VENV_PY" "$MAIN_PY" "$@"
fi
exec "$VENV_PY" "$MAIN_PY" "$@"
"""


def _load_serif_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for font_path in SERIF_FONT_CANDIDATES:
        if os.path.exists(font_path):
            return ImageFont.truetype(font_path, size=size)
    return ImageFont.load_default()


def _create_squircle_mask(canvas_size: int, margin: int, exponent: float = 4.6) -> Image.Image:
    half = (canvas_size - 2 * margin) / 2.0
    center = canvas_size / 2.0
    mask = Image.new("L", (canvas_size, canvas_size), 0)
    pixels = mask.load()

    for y in range(canvas_size):
        dy = abs((y + 0.5 - center) / half)
        if dy > 1.02:
            continue
        dy_pow = dy**exponent
        for x in range(canvas_size):
            dx = abs((x + 0.5 - center) / half)
            if dx > 1.02:
                continue
            val = (dx**exponent + dy_pow) ** (1.0 / exponent)
            if val <= 0.995:
                pixels[x, y] = 255
            elif val < 1.005:
                alpha = int(255 * (1.005 - val) / 0.010)
                pixels[x, y] = max(0, min(255, alpha))
    return mask


def _create_diagonal_gradient(size: int) -> Image.Image:
    """Blend Dark Slate (#1E2530) through deep forest (#153E2E) into emerald green (#138A36)."""
    stops = (
        (0.0, (24, 31, 42)),
        (0.42, (25, 48, 52)),
        (0.76, (19, 108, 49)),
        (1.0, (22, 148, 60)),
    )
    img = Image.new("RGBA", (size, size))
    pixels = img.load()
    denom = 2.0 * (size - 1)

    for y in range(size):
        for x in range(size):
            t = (x + y) / denom
            r, g, b = stops[-1][1]
            for idx in range(len(stops) - 1):
                t0, c0 = stops[idx]
                t1, c1 = stops[idx + 1]
                if t <= t1:
                    local = (t - t0) / (t1 - t0)
                    r = int(c0[0] + (c1[0] - c0[0]) * local)
                    g = int(c0[1] + (c1[1] - c0[1]) * local)
                    b = int(c0[2] + (c1[2] - c0[2]) * local)
                    break
            pixels[x, y] = (r, g, b, 255)
    return img


def _draw_leaf_emblem(canvas: Image.Image) -> None:
    overlay = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    tip = (792, 232)
    base = (616, 392)
    steps = 48
    upper_pts: list[tuple[float, float]] = []
    lower_pts: list[tuple[float, float]] = []

    ctrl_upper = (650, 224)
    ctrl_lower = (782, 376)

    for i in range(steps + 1):
        t = i / steps
        mt = 1.0 - t
        ux = mt * mt * base[0] + 2 * mt * t * ctrl_upper[0] + t * t * tip[0]
        uy = mt * mt * base[1] + 2 * mt * t * ctrl_upper[1] + t * t * tip[1]
        upper_pts.append((ux, uy))

        lx = mt * mt * tip[0] + 2 * mt * t * ctrl_lower[0] + t * t * base[0]
        ly = mt * mt * tip[1] + 2 * mt * t * ctrl_lower[1] + t * t * base[1]
        lower_pts.append((lx, ly))

    polygon = upper_pts + lower_pts
    draw.polygon(polygon, fill=(74, 222, 128, 235))

    vein_pts: list[tuple[float, float]] = []
    ctrl_vein = (700, 310)
    stem_start = (590, 416)
    vein_end = (764, 258)
    for i in range(25):
        t = i / 24
        mt = 1.0 - t
        vx = mt * mt * stem_start[0] + 2 * mt * t * ctrl_vein[0] + t * t * vein_end[0]
        vy = mt * mt * stem_start[1] + 2 * mt * t * ctrl_vein[1] + t * t * vein_end[1]
        vein_pts.append((vx, vy))
    draw.line(vein_pts, fill=(20, 83, 45, 220), width=11, joint="curve")

    canvas.alpha_composite(overlay)


def _draw_tex_monogram(canvas: Image.Image) -> None:
    font = _load_serif_font(278)
    shadow_layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    text_layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    shadow_draw = ImageDraw.Draw(shadow_layer)
    text_draw = ImageDraw.Draw(text_layer)

    glyphs = (
        ("T", 228, 366),
        ("E", 404, 420),
        ("X", 584, 366),
    )

    for char, gx, gy in glyphs:
        shadow_draw.text((gx, gy + 12), char, font=font, fill=(10, 18, 28, 125))
        text_draw.text((gx, gy), char, font=font, fill=(248, 250, 252, 255))

    shadow_layer = shadow_layer.filter(ImageFilter.GaussianBlur(radius=10))
    canvas.alpha_composite(shadow_layer)
    canvas.alpha_composite(text_layer)

    accent_layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    accent_draw = ImageDraw.Draw(accent_layer)
    accent_draw.rounded_rectangle(
        (232, 738, 792, 756),
        radius=9,
        fill=(134, 239, 172, 210),
    )
    canvas.alpha_composite(accent_layer)


def render_master_icon() -> Image.Image:
    size = 1024
    margin = 100
    master = Image.new("RGBA", (size, size), (0, 0, 0, 0))

    squircle_mask = _create_squircle_mask(size, margin)

    shadow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    shadow_fill = Image.new("RGBA", (size, size), (8, 15, 26, 115))
    shadow.paste(shadow_fill, (0, 18), squircle_mask)
    shadow = shadow.filter(ImageFilter.GaussianBlur(radius=22))
    master.alpha_composite(shadow)

    gradient = _create_diagonal_gradient(size)
    body = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    body.paste(gradient, (0, 0), squircle_mask)

    glow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    glow_draw = ImageDraw.Draw(glow)
    glow_draw.ellipse((420, 420, 1020, 1020), fill=(52, 211, 153, 52))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=64))
    clipped_glow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    clipped_glow.paste(glow, (0, 0), squircle_mask)
    body.alpha_composite(clipped_glow)

    inner_mask = _create_squircle_mask(size, margin + 6)
    rim_alpha = Image.new("L", (size, size), 0)
    outer_px = squircle_mask.load()
    inner_px = inner_mask.load()
    rim_px = rim_alpha.load()
    for y in range(size):
        vertical_fade = max(0.18, 1.0 - (y / size) * 0.82)
        for x in range(size):
            diff = max(0, outer_px[x, y] - inner_px[x, y])
            if diff:
                rim_px[x, y] = int(diff * 0.28 * vertical_fade)
    rim_fill = Image.new("RGBA", (size, size), (255, 255, 255, 255))
    body.paste(rim_fill, (0, 0), rim_alpha)

    master.alpha_composite(body)
    _draw_leaf_emblem(master)
    _draw_tex_monogram(master)
    return master


def _pack_apple_icns(chunks: list[tuple[bytes, bytes]]) -> bytes:
    toc_payload = b"".join(ostype + struct.pack(">I", 8 + len(data)) for ostype, data in chunks)
    toc_chunk = b"TOC " + struct.pack(">I", 8 + len(toc_payload)) + toc_payload
    body = b"".join(ostype + struct.pack(">I", 8 + len(data)) + data for ostype, data in chunks)
    total_len = 8 + len(toc_chunk) + len(body)
    return b"icns" + struct.pack(">I", total_len) + toc_chunk + body


def build_icns(dest_icns: Path) -> None:
    master = render_master_icon()
    dest_icns.parent.mkdir(parents=True, exist_ok=True)
    tmp_base = "/tmp" if os.path.isdir("/tmp") else None

    with tempfile.TemporaryDirectory(prefix="texa_icon_", dir=tmp_base) as tmp_dir:
        iconset_dir = Path(tmp_dir) / "AppIcon.iconset"
        iconset_dir.mkdir(parents=True, exist_ok=True)

        resized_cache: dict[int, Image.Image] = {1024: master}
        icns_chunks: list[tuple[bytes, bytes]] = []
        for filename, px, ostype in ICONSET_SPECS:
            if px not in resized_cache:
                resized_cache[px] = master.resize((px, px), Image.Resampling.LANCZOS)
            png_path = iconset_dir / filename
            dpi = (144, 144) if "@2x" in filename else (72, 72)
            resized_cache[px].save(png_path, format="PNG", dpi=dpi)
            icns_chunks.append((ostype, png_path.read_bytes()))

        env = dict(os.environ, TMPDIR=tmp_dir)
        result = subprocess.run(
            ["/usr/bin/iconutil", "-c", "icns", str(iconset_dir), "-o", str(dest_icns)],
            env=env,
            capture_output=True,
            check=False,
        )
        if result.returncode != 0 or not dest_icns.is_file():
            dest_icns.write_bytes(_pack_apple_icns(icns_chunks))


def write_info_plist(plist_path: Path) -> None:
    info = {
        "CFBundleName": "TexA",
        "CFBundleDisplayName": "TẽxA",
        "CFBundleIdentifier": "com.texa.desktop",
        "CFBundleVersion": "1.0.0",
        "CFBundleShortVersionString": "1.0.0",
        "CFBundleExecutable": "TexA",
        "CFBundleIconFile": "AppIcon",
        "CFBundlePackageType": "APPL",
        "LSMinimumSystemVersion": "12.0",
        "LSArchitecturePriority": ["arm64", "x86_64"],
        "NSHighResolutionCapable": True,
        "NSSupportsAutomaticGraphicsSwitching": True,
    }
    plist_path.parent.mkdir(parents=True, exist_ok=True)
    with plist_path.open("wb") as fp:
        plistlib.dump(info, fp, sort_keys=False)


def write_launcher(executable_path: Path) -> None:
    executable_path.parent.mkdir(parents=True, exist_ok=True)
    executable_path.write_text(LAUNCHER_SCRIPT, encoding="utf-8")
    current_mode = executable_path.stat().st_mode
    executable_path.chmod(current_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def register_bundle(bundle_path: Path) -> None:
    lsregister = Path(
        "/System/Library/Frameworks/CoreServices.framework/Frameworks/"
        "LaunchServices.framework/Support/lsregister"
    )
    if lsregister.is_file():
        subprocess.run(
            [str(lsregister), "-f", str(bundle_path)],
            capture_output=True,
            check=False,
        )
    os.utime(bundle_path, None)


def build_app_bundle() -> Path:
    if APP_BUNDLE.exists():
        shutil.rmtree(APP_BUNDLE)

    contents_dir = APP_BUNDLE / "Contents"
    macos_dir = contents_dir / "MacOS"
    resources_dir = contents_dir / "Resources"

    write_info_plist(contents_dir / "Info.plist")
    write_launcher(macos_dir / "TexA")
    build_icns(resources_dir / "AppIcon.icns")
    register_bundle(APP_BUNDLE)
    return APP_BUNDLE


if __name__ == "__main__":
    bundle = build_app_bundle()
    print(f"Built macOS application bundle: {bundle}")
