"""Framework-independent Pillow visualization renderer for Schema v1.0 outputs."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont, ImageOps

_DEFAULT_PALETTE: list[tuple[int, int, int]] = [
    (255, 56, 56),
    (56, 178, 255),
    (72, 249, 10),
    (255, 194, 15),
    (207, 97, 255),
    (255, 112, 31),
    (0, 212, 187),
    (255, 157, 151),
    (82, 0, 255),
    (132, 204, 22),
]


def get_class_color(
    class_id: int,
    class_colors: dict[int | str, tuple[int, int, int]] | None = None,
) -> tuple[int, int, int]:
    """Return a deterministic RGB color for a class ID."""
    if class_colors:
        if class_id in class_colors:
            return tuple(int(c) for c in class_colors[class_id])  # type: ignore[return-value]
        if str(class_id) in class_colors:
            return tuple(int(c) for c in class_colors[str(class_id)])  # type: ignore[return-value]
    return _DEFAULT_PALETTE[abs(int(class_id)) % len(_DEFAULT_PALETTE)]


def _open_rgb_image(image_source: Path | str | Image.Image) -> Image.Image:
    if isinstance(image_source, Image.Image):
        return ImageOps.exif_transpose(image_source).convert("RGB")
    with Image.open(image_source) as img:
        return ImageOps.exif_transpose(img).convert("RGB")


def _load_font(font_size: int = 14) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    for candidate in ("arial.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(candidate, size=font_size)
        except OSError:
            continue
    return ImageFont.load_default()


def render_predictions(
    image_source: Path | str | Image.Image,
    prediction: dict[str, Any],
    *,
    show_labels: bool = True,
    show_conf: bool = True,
    draw_boxes: bool = True,
    draw_polygons: bool = True,
    line_width: int = 2,
    fill_alpha: int = 70,
    font_size: int = 14,
    class_colors: dict[int | str, tuple[int, int, int]] | None = None,
    output_path: Path | str | None = None,
) -> Image.Image:
    """Render Schema v1.0 boxes and polygons onto an image at original resolution."""
    base = _open_rgb_image(image_source).convert("RGBA")
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    overlay_draw = ImageDraw.Draw(overlay, "RGBA")
    draw = ImageDraw.Draw(base, "RGBA")
    font = _load_font(font_size=font_size)
    img_w, img_h = base.size

    for det in prediction.get("detections", []):
        class_id = int(det.get("class_id", 0))
        class_name = str(det.get("class_name", class_id))
        confidence = float(det.get("confidence", 0.0))
        color = get_class_color(class_id, class_colors=class_colors)

        # Draw polygons first so bbox and label remain crisp
        if draw_polygons:
            polys = det.get("polygons")
            if not polys and det.get("polygon"):
                polys = [det["polygon"]]
            if polys:
                fill_rgba = (*color, max(0, min(255, int(fill_alpha))))
                outline_rgba = (*color, 230)
                for poly in polys:
                    if len(poly) < 3:
                        continue
                    flat_pts = [(float(p[0]), float(p[1])) for p in poly]
                    overlay_draw.polygon(flat_pts, fill=fill_rgba, outline=outline_rgba)
                    draw.line(flat_pts + [flat_pts[0]], fill=outline_rgba, width=max(1, line_width))

        bbox = det.get("bbox")
        if not bbox:
            continue
        x1 = float(bbox["x1"])
        y1 = float(bbox["y1"])
        x2 = float(bbox["x2"])
        y2 = float(bbox["y2"])

        if draw_boxes:
            draw.rectangle([x1, y1, x2, y2], outline=(*color, 255), width=max(1, line_width))

        if show_labels or show_conf:
            parts = []
            if show_labels:
                parts.append(class_name)
            if show_conf:
                parts.append(f"{confidence:.2f}")
            label_text = " ".join(parts)

            text_bbox = draw.textbbox((0, 0), label_text, font=font)
            tw = text_bbox[2] - text_bbox[0]
            th = text_bbox[3] - text_bbox[1]
            pad_x, pad_y = 4, 2
            box_w = tw + 2 * pad_x
            box_h = th + 2 * pad_y

            lx1 = max(0.0, min(x1, float(max(0, img_w - box_w))))
            ly1 = y1 - box_h if y1 >= box_h else min(float(max(0, img_h - box_h)), y1)
            lx2 = min(float(img_w), lx1 + box_w)
            ly2 = min(float(img_h), ly1 + box_h)

            draw.rectangle([lx1, ly1, lx2, ly2], fill=(*color, 230))
            draw.text((lx1 + pad_x, ly1 + pad_y - text_bbox[1]), label_text, fill=(255, 255, 255, 255), font=font)

    composited = Image.alpha_composite(base, overlay).convert("RGB")
    if output_path is not None:
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        composited.save(out)
    return composited
