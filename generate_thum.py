import os
import argparse
import json
from PIL import Image, ImageDraw, ImageFont, ImageFilter
from pathlib import Path

import os as _os
_BASE = _os.path.dirname(_os.path.abspath(__file__))
OUTPUT_DIR = _os.path.join(_BASE, "static", "images", "output")
FONT_DIR   = _os.path.join(_BASE, "fonts")

def get_font(font_name: str, size: int) -> ImageFont.FreeTypeFont:
    if not font_name:
        return ImageFont.load_default()
    candidates = [
        font_name,
        os.path.join(FONT_DIR, os.path.basename(font_name)),
        f"/usr/share/fonts/truetype/{os.path.basename(font_name)}",
        f"/Library/Fonts/{os.path.basename(font_name)}",
        f"C:/Windows/Fonts/{os.path.basename(font_name)}",
    ]
    for path in candidates:
        try:
            return ImageFont.truetype(path, size)
        except (IOError, OSError):
            continue
    print(f"  [WARN] フォント '{font_name}' が見つかりません。デフォルト使用。")
    return ImageFont.load_default()

def measure_text(text: str, font) -> tuple[int, int]:
    """Return (width, height) of text with given font."""
    bbox = font.getbbox(text)
    return bbox[2] - bbox[0], bbox[3] - bbox[1]

def fit_font_size(text: str, font_name: str, max_w: int, max_h: int,
                  start_size: int = 200, min_size: int = 6) -> tuple[ImageFont.FreeTypeFont, int]:
    """Binary search for largest font size that fits within max_w x max_h."""
    lo, hi = min_size, min(start_size, max_h * 2)
    best_font = get_font(font_name, min_size)
    best_size = min_size
    while lo <= hi:
        mid = (lo + hi) // 2
        f = get_font(font_name, mid)
        w, h = measure_text(text, f)
        if w <= max_w and h <= max_h:
            best_font = f
            best_size = mid
            lo = mid + 1
        else:
            hi = mid - 1
    return best_font, best_size

def draw_text_with_effects(draw: ImageDraw.Draw, img: Image.Image,
                           x: int, y: int, text: str, font,
                           color: str,
                           outline: bool, outline_color: str,
                           shadow: bool, shadow_color: str,
                           glow: bool, glow_color: str):
    """Draw text with optional shadow, glow, and outline effects."""

    # ── Glow (rendered on a separate layer, blurred) ──────────────────────
    if glow:
        glow_layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
        gd = ImageDraw.Draw(glow_layer)
        for dx in range(-3, 4):
            for dy in range(-3, 4):
                gd.text((x + dx, y + dy), text, font=font, fill=glow_color)
        glow_layer = glow_layer.filter(ImageFilter.GaussianBlur(radius=4))
        img.paste(glow_layer, (0, 0), glow_layer)

    # ── Shadow ────────────────────────────────────────────────────────────
    if shadow:
        draw.text((x + 3, y + 3), text, font=font, fill=shadow_color)

    # ── Outline / stroke ──────────────────────────────────────────────────
    if outline:
        draw.text((x, y), text, font=font, fill=color,
                  stroke_width=2, stroke_fill=outline_color)
    else:
        draw.text((x, y), text, font=font, fill=color)

def hex_to_rgba(hex_color: str, alpha: int = 255):
    hex_color = hex_color.lstrip('#')
    if len(hex_color) == 3:
        hex_color = ''.join(c*2 for c in hex_color)
    r, g, b = int(hex_color[0:2], 16), int(hex_color[2:4], 16), int(hex_color[4:6], 16)
    return (r, g, b, alpha)

def generate_thumbnail(lang: str, regions: list, template: Image.Image) -> str:
    img  = template.copy().convert("RGBA")
    draw = ImageDraw.Draw(img)

    for region in regions:
        text         = str(region.get("text", "")).strip()
        if not text:
            continue
        font_name    = str(region.get("font", "ariblk.ttf")).strip()
        color        = str(region.get("color", "#FFFFFF")).strip()
        outline      = bool(region.get("outline", False))
        outline_color = str(region.get("outlineColor", "#000000")).strip()
        shadow       = bool(region.get("shadow", False))
        shadow_color = str(region.get("shadowColor", "#000000")).strip()
        glow         = bool(region.get("glow", False))
        glow_color   = str(region.get("glowColor", "#FFFFFF")).strip()

        rx   = int(region.get("x", 0))
        ry   = int(region.get("y", 0))
        rw   = int(region.get("w", 200))
        rh   = int(region.get("h", 50))
        orig_size = int(region.get("fontSize", 36))

        # Fit font size inside bounding box
        font, fitted_size = fit_font_size(text, font_name, rw, rh, start_size=orig_size)

        # Center text inside region
        tw, th = measure_text(text, font)
        tx = rx + (rw - tw) // 2
        ty = ry + (rh - th) // 2

        draw_text_with_effects(draw, img, tx, ty, text, font,
                               color, outline, outline_color,
                               shadow, shadow_color, glow, glow_color)

    # Convert back to RGB for JPEG output
    final = img.convert("RGB")
    Path(OUTPUT_DIR).mkdir(parents=True, exist_ok=True)
    output_path = os.path.join(OUTPUT_DIR, f"thumbnail_{lang}.jpg")
    final.save(output_path, "JPEG", quality=95)
    return output_path

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--payload-json", type=str, required=True)
    args = parser.parse_args()

    payload      = json.loads(args.payload_json)
    template_path = payload.get("templatePath", "static/images/template.jpg")
    translations  = payload.get("translations", {})  # { lang: [region, ...] }

    if not os.path.exists(template_path):
        print(f"ERROR: テンプレートが見つかりません: {template_path}")
        raise SystemExit(1)

    template = Image.open(template_path)
    print(f"テンプレート: {template_path} ({template.width}x{template.height})")

    results = []
    langs   = sorted(translations.keys())
    for idx, lang in enumerate(langs):
        print(f"[{idx+1}/{len(langs)}] {lang} ...", end=" ", flush=True)
        try:
            path = generate_thumbnail(lang, translations[lang], template)
            print(f"OK -> {path}")
            results.append({"lang": lang, "success": True, "path": path})
        except Exception as e:
            print(f"ERROR: {e}")
            results.append({"lang": lang, "success": False, "error": str(e)})

    ok = sum(1 for r in results if r["success"])
    print(f"\n完了: {ok}/{len(results)}")
    print(f"RESULTS_JSON:{json.dumps(results, ensure_ascii=False)}")

if __name__ == "__main__":
    main()