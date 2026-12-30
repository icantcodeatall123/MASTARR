"""Drawing posters, backgrounds and title cards (after Posterizarr's ImageMagick commands): the artwork cropped to
size, a gradient up from the bottom (or an overlay image), a border, then the title, wrapped and sized to fill a text
box without leaving it (a long title on two lines rather than small on one), or the title's logo in that box; season
posters and title cards add their label (SEASON 1, SEASON 1 • EPISODE 4) in a box of its own."""

from __future__ import annotations

import io
import logging
from dataclasses import dataclass
from pathlib import Path

import regex
from PIL import Image, ImageDraw, ImageOps

from mastarr.core.config import get_env
from mastarr.posters import fonts
from mastarr.settings.sections import PosterStyle

log = logging.getLogger(__name__)

POSTER = (2000, 3000)
WIDE = (3840, 2160)
MARKER = b"Made with Mastarr"  # the JPEG comment that tells Mastarr's images apart
SIZES = {"poster": POSTER, "season": POSTER, "collection": POSTER, "background": WIDE, "titlecard": WIDE}


def overlays_dir() -> Path:
    return get_env().config_dir / "posters" / "overlays"


def overlay_files() -> list[str]:
    folder = overlays_dir()
    return sorted(p.name for p in folder.iterdir() if p.suffix.lower() == ".png") if folder.is_dir() else []


def add_overlay(file_name: str, data: bytes) -> str:
    """Keep an uploaded overlay (a PNG the size of a poster or wider, transparent where the art shows through)."""
    base = Path(file_name).name.strip()
    if not base.lower().endswith(".png"):
        raise ValueError("Overlays are PNG files")
    try:
        with Image.open(io.BytesIO(data)) as image:
            image.verify()
    except Exception as e:  # noqa: BLE001 - Pillow raises several kinds for a file that isn't a PNG
        raise ValueError("That file isn't a PNG Mastarr can read") from e
    folder = overlays_dir()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / base).write_bytes(data)
    return base


def open_image(data: bytes) -> Image.Image:
    """Raises OSError for anything that isn't an image Pillow can read (huge ones included)."""
    try:
        image = Image.open(io.BytesIO(data))
        image = ImageOps.exif_transpose(image)
        return image.convert("RGBA")
    except Image.DecompressionBombError as e:
        raise OSError("That image is too big") from e


def cover(image: Image.Image, size: tuple[int, int]) -> Image.Image:
    """Scale to fill `size` and crop the overflow, centred (top-centred for tall art on wide frames is the same here)."""
    return ImageOps.fit(image, size, Image.Resampling.LANCZOS, centering=(0.5, 0.5))


def gradient(size: tuple[int, int], strength: int) -> Image.Image:
    """Black rising from the bottom: clear at 45% of the height, `strength`% opaque at the bottom edge."""
    height = size[1]
    start = int(height * 0.45)
    column = Image.new("L", (1, height), 0)
    top = max(0, min(255, round(255 * strength / 100)))
    for y in range(start, height):
        t = (y - start) / max(1, height - start)
        column.putpixel((0, y), round(top * t**1.4))
    alpha = column.resize(size)
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    layer.putalpha(alpha)
    return layer


def _overlay(image: Image.Image, style: PosterStyle) -> Image.Image:
    if not style.add_overlay:
        return image
    if style.overlay_file:
        path = overlays_dir() / Path(style.overlay_file).name
        if path.is_file():
            try:
                layer = Image.open(path).convert("RGBA").resize(image.size, Image.Resampling.LANCZOS)
                return Image.alpha_composite(image, layer)
            except OSError as e:
                log.warning("Couldn't use the overlay %s: %s", path.name, e)
    return Image.alpha_composite(image, gradient(image.size, style.overlay_strength))


def _border(image: Image.Image, style: PosterStyle) -> Image.Image:
    if not style.add_border or style.border_width <= 0:
        return image
    # the outline is drawn inwards from the box: a frame `border_width` wide, flush with the edges
    ImageDraw.Draw(image).rectangle((0, 0, image.width - 1, image.height - 1), outline=style.border_color, width=style.border_width)
    return image


def break_lines(text: str, symbols: str) -> str:
    """New lines at the chosen symbols (Posterizarr's NewLineOnSpecificSymbols): " - " becomes a break, ":" keeps its
    colon and breaks after it."""
    for symbol in (s for s in symbols.split("|") if s):
        if symbol.strip() == "":
            continue
        if symbol.strip() == symbol:
            text = text.replace(f"{symbol} ", f"{symbol}\n")
        else:
            text = text.replace(symbol, "\n")
    return regex.sub(r"[ \t]*\n[ \t]*", "\n", text).strip()


@dataclass
class Fitted:
    lines: list[str]
    size: int
    line_height: int
    complete: bool = True  # False: cut off at the smallest size


def _wrap(text: str, font: object, width: int, stroke: int) -> list[str] | None:
    """Greedy word wrap; None when a single word doesn't fit."""
    out: list[str] = []
    for paragraph in text.split("\n"):
        line = ""
        for word in paragraph.split():
            candidate = f"{line} {word}".strip()
            if font.getlength(candidate) + 2 * stroke <= width:  # type: ignore[attr-defined]
                line = candidate
                continue
            if not line:
                return None
            out.append(line)
            line = word
            if font.getlength(word) + 2 * stroke > width:  # type: ignore[attr-defined]
                return None
        out.append(line)
    return [x for x in out if x]


def fit(text: str, font_name: str, width: int, height: int, smallest: int, largest: int, spacing: int, stroke: int) -> Fitted:
    """The largest size between `smallest` and `largest` at which the wrapped text fits the box (Posterizarr's
    -size WxH caption: with a pointsize range); at `smallest` whatever doesn't fit is cut off with an ellipsis."""
    lo, hi = min(smallest, largest), max(smallest, largest)
    best: Fitted | None = None
    while lo <= hi:
        size = (lo + hi) // 2
        font = fonts.load(font_name, size)
        lines = _wrap(text, font, width, stroke)
        line_height = _line_height(font) + spacing
        if lines is not None and len(lines) * line_height - spacing <= height:
            best = Fitted(lines, size, line_height)
            lo = size + 1
        else:
            hi = size - 1
    if best is not None:
        return best
    size = min(smallest, largest)
    font = fonts.load(font_name, size)
    line_height = _line_height(font) + spacing
    rows = max(1, (height + spacing) // max(1, line_height))
    words = text.replace("\n", " ").split()
    lines, line = [], ""
    for word in words:
        candidate = f"{line} {word}".strip()
        if font.getlength(candidate) <= width or not line:
            line = candidate
        else:
            lines.append(line)
            line = word
    lines.append(line)
    if len(lines) > rows:
        lines = lines[:rows]
        lines[-1] = lines[-1].rstrip(" .,:;-") + "…"
    lines = [_clip(x, font, width) for x in lines]
    return Fitted(lines, size, line_height, complete=False)


def _clip(line: str, font: object, width: int) -> str:
    while line and font.getlength(line) > width:  # type: ignore[attr-defined]
        line = line[:-2].rstrip() + "…"
    return line


def _line_height(font: object) -> int:
    ascent, descent = font.getmetrics()  # type: ignore[attr-defined]
    return ascent + descent


def two_lines(text: str, font: object) -> list[str] | None:
    """The text on two lines as even as can be: its own break (at a symbol) when it has exactly one, else between the
    words where the longer line is the shortest. None for a single word."""
    lines = text.split("\n")
    if len(lines) == 2:
        return lines
    words = text.replace("\n", " ").split()
    if len(words) < 2:
        return None

    def longer(k: int) -> float:
        return max(font.getlength(" ".join(words[:k])), font.getlength(" ".join(words[k:])))  # type: ignore[attr-defined]

    k = min(range(1, len(words)), key=longer)
    return [" ".join(words[:k]), " ".join(words[k:])]


def fit_lines(lines: list[str], font_name: str, width: int, height: int, smallest: int, largest: int, spacing: int, stroke: int) -> Fitted | None:
    """The largest size between `smallest` and `largest` at which these lines, as they are, fit the box."""
    lo, hi = min(smallest, largest), max(smallest, largest)
    best: Fitted | None = None
    while lo <= hi:
        size = (lo + hi) // 2
        font = fonts.load(font_name, size)
        line_height = _line_height(font) + spacing
        if all(font.getlength(line) + 2 * stroke <= width for line in lines) and len(lines) * line_height - spacing <= height:  # type: ignore[attr-defined]
            best = Fitted(lines, size, line_height)
            lo = size + 1
        else:
            hi = size - 1
    return best


def draw_text(image: Image.Image, text: str, style: PosterStyle, box: tuple[int, int, int, int], size_range: tuple[int, int], wrap: bool = True) -> None:
    """Fit `text` into `box` (x, y, width, height) and draw it centred, aligned in the box as `style.gravity` says.
    With `style.two_lines` (and `wrap`), text that would come out under `style.two_lines_below` on one line goes onto
    two when that makes it bigger, the box growing by its height to hold the second line: upwards for text at the
    bottom of the box, downwards for text at the top, both ways in the middle."""
    if not text.strip():
        return
    x, y, width, height = box
    stroke = style.stroke_width if style.add_stroke else 0
    shown = text.upper() if style.all_caps else text
    broken = break_lines(shown, style.new_line_symbols)
    fitted = fit(broken, style.font, width, height, size_range[0], size_range[1], style.line_spacing, stroke)
    if not fitted.complete and broken != shown:
        # the new lines at symbols make it too tall for the box: wrap it as one line of text instead
        fitted = fit(shown, style.font, width, height, size_range[0], size_range[1], style.line_spacing, stroke)
    if wrap and style.two_lines and (not fitted.complete or fitted.size < style.two_lines_below):
        lines = two_lines(broken, fonts.load(style.font, 100))
        taller = fit_lines(lines, style.font, width, height * 2, size_range[0], size_range[1], style.line_spacing, stroke) if lines else None
        if taller is not None and taller.size > fitted.size:
            fitted = taller
            grown = y - height if style.gravity == "south" else y - height // 2 if style.gravity == "center" else y
            top_edge = max(0, grown)
            y, height = top_edge, height * 2 - (top_edge - grown)
    font = fonts.load(style.font, fitted.size)
    block = len(fitted.lines) * fitted.line_height - style.line_spacing
    top = y + (height - block if style.gravity == "south" else (height - block) // 2 if style.gravity == "center" else 0)
    draw = ImageDraw.Draw(image)
    for i, line in enumerate(fitted.lines):
        draw.text((x + width / 2, top + i * fitted.line_height), line, font=font, fill=style.font_color, anchor="ma", stroke_width=stroke, stroke_fill=style.stroke_color if stroke else None)


def draw_logo(image: Image.Image, logo: Image.Image, style: PosterStyle, box: tuple[int, int, int, int]) -> None:
    x, y, width, height = box
    fitted = ImageOps.contain(logo, (width, height), Image.Resampling.LANCZOS)
    left = x + (width - fitted.width) // 2
    top = y + (height - fitted.height if style.gravity == "south" else (height - fitted.height) // 2 if style.gravity == "center" else 0)
    image.alpha_composite(fitted, (left, top))


def text_box(size: tuple[int, int], width: int, height: int, offset: int) -> tuple[int, int, int, int]:
    """A box `width` x `height`, centred, its bottom `offset` above the image's bottom edge."""
    w = min(width, size[0])
    return ((size[0] - w) // 2, size[1] - offset - height, w, height)


def compose(kind: str, art: Image.Image, style: PosterStyle, title: str = "", label: str = "", logo: Image.Image | None = None) -> Image.Image:
    """The finished image (RGB) for `kind`: poster, season, collection, background or titlecard."""
    size = SIZES[kind]
    image = cover(art.convert("RGBA"), size)
    image = _overlay(image, style)
    if style.add_text and (title or logo is not None):
        box = text_box(size, style.box_width, style.box_height, style.offset)
        if logo is not None and style.text_source == "logo":
            draw_logo(image, logo.convert("RGBA"), style, box)
        else:
            draw_text(image, title, style, box, (style.min_size, style.max_size))
    if label:
        height = round(style.label_size * 1.35)
        box = text_box(size, style.box_width, height, style.label_offset)
        draw_text(image, label, style, box, (max(10, style.label_size // 2), style.label_size), wrap=False)
    image = _border(image, style)
    return image.convert("RGB")


def to_jpeg(image: Image.Image, quality: int = 92) -> bytes:
    out = io.BytesIO()
    image.save(out, "JPEG", quality=quality, optimize=True, progressive=True, comment=MARKER)
    return out.getvalue()


def thumbnail(data: bytes, width: int) -> bytes:
    """A small copy for grids: JPEG's draft mode decodes at a fraction of the size, so this is quick even for 4K."""
    with Image.open(io.BytesIO(data)) as image:
        image.draft("RGB", (width, width * 2))
        small = image.convert("RGB")
    small.thumbnail((width, width * 2), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    small.save(out, "JPEG", quality=86, optimize=True)
    return out.getvalue()


def made_by_mastarr(data: bytes) -> bool:
    """Whether a JPEG carries Mastarr's comment (a poster Mastarr made, already in Plex)."""
    try:
        return Image.open(io.BytesIO(data)).info.get("comment", b"") == MARKER
    except OSError:
        return False


def label_for(fmt: str, season: int | None, episode: int | None) -> str:
    """SEASON {season} • EPISODE {episode}; season 0 is Specials."""
    if not fmt:
        return ""
    if season == 0 and "{episode}" not in fmt:
        return "Specials"
    return fmt.replace("{season}", str(season if season is not None else "")).replace("{episode}", str(episode if episode is not None else "")).strip()
