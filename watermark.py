#!/usr/bin/env python3
"""Composite a PNG watermark onto images, filtered by the timestamp in their filename."""

import argparse
import re
import sys
from datetime import datetime, time
from pathlib import Path

try:
    from PIL import Image, ImageOps, JpegImagePlugin
except ImportError:
    print("Error: Pillow is required. Install it with: pip install -r requirements.txt", file=sys.stderr)
    sys.exit(1)

ORIENTATIONS = ("top-left", "top-right", "bottom-left", "bottom-right")
DEFAULT_EXTENSIONS = "jpg,png"

# Timestamp shapes recognised in filenames, longest first so a full stamp is not
# shadowed by the bare date inside it. Group order feeds datetime(*ints).
TIMESTAMP_PATTERNS = [
    re.compile(r"(\d{4})(\d{2})(\d{2})[_-](\d{2})(\d{2})(\d{2})"),        # 20260814_131500
    re.compile(r"(\d{4})-(\d{2})-(\d{2})[_ T](\d{2})-(\d{2})-(\d{2})"),   # 2026-08-14_13-15-00
    re.compile(r"(\d{4})(\d{2})(\d{2})[_-](\d{2})(\d{2})"),               # 20260814_1315
    re.compile(r"(\d{4})-(\d{2})-(\d{2})[_ T](\d{2})-(\d{2})"),           # 2026-08-14_13-15
    re.compile(r"(\d{4})-(\d{2})-(\d{2})"),                               # 2026-08-14
    re.compile(r"(\d{4})(\d{2})(\d{2})"),                                 # 20260814
]


# ---------------------------------------------------------------------------
# Filename timestamps
# ---------------------------------------------------------------------------


def parse_timestamp(name: str) -> datetime | None:
    """Extract the first recognisable timestamp from a filename. None if there is none.

    Treated as UTC, matching what `buffer_post.py download` writes.
    """
    for pattern in TIMESTAMP_PATTERNS:
        m = pattern.search(name)
        if not m:
            continue
        try:
            return datetime(*(int(g) for g in m.groups()))
        except ValueError:
            continue  # e.g. a 9-digit run that looks like a date but isn't
    return None


def _parse_bound(value: str, *, end: bool) -> datetime:
    """Parse --start/--end. A bare date snaps to the start or end of that day."""
    raw = value.strip()
    compact = re.fullmatch(r"(\d{4})(\d{2})(\d{2})", raw)
    if compact:
        day = datetime(*(int(g) for g in compact.groups()))
        date_only = True
    else:
        try:
            day = datetime.fromisoformat(raw.replace("Z", ""))
        except ValueError:
            raise argparse.ArgumentTypeError(
                f"invalid date '{value}'. Use 2026-08-14, 20260814, or 2026-08-14T13:15"
            )
        date_only = len(raw) <= 10
    if date_only:
        return datetime.combine(day.date(), time.max if end else time.min)
    return day


def _start_type(value: str) -> datetime:
    return _parse_bound(value, end=False)


def _end_type(value: str) -> datetime:
    return _parse_bound(value, end=True)


def _percent_type(value: str) -> float:
    try:
        pct = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"'{value}' is not a number")
    if not 0 < pct <= 1000:
        raise argparse.ArgumentTypeError("must be greater than 0 and at most 1000")
    return pct


def _quality_type(value: str):
    """--quality: 'keep' (re-use the source's JPEG tables) or 1-95."""
    if value.strip().lower() == "keep":
        return "keep"
    try:
        q = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"'{value}' is not 'keep' or a number")
    if not 1 <= q <= 95:
        raise argparse.ArgumentTypeError("must be 'keep' or between 1 and 95")
    return q


def _opacity_type(value: str) -> float:
    try:
        pct = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"'{value}' is not a number")
    if not 0 <= pct <= 100:
        raise argparse.ArgumentTypeError("must be between 0 and 100")
    return pct


# ---------------------------------------------------------------------------
# File discovery
# ---------------------------------------------------------------------------


def normalise_extensions(raw: str) -> set[str]:
    """'JPG, .png' -> {'.jpg', '.png'}. Case-insensitive, leading dot optional."""
    exts = set()
    for part in raw.split(","):
        part = part.strip().lower().lstrip(".")
        if part:
            exts.add(f".{part}")
    if not exts:
        print("Error: --files did not contain any extension.", file=sys.stderr)
        sys.exit(1)
    return exts


def collect_files(
    folder: Path,
    extensions: set[str],
    *,
    recursive: bool,
    start: datetime | None,
    end: datetime | None,
    watermark: Path,
) -> tuple[list[tuple[Path, datetime | None]], int, int]:
    """Return ([(path, timestamp)], skipped_by_date, skipped_undated), sorted by path."""
    it = folder.rglob("*") if recursive else folder.glob("*")
    matched: list[tuple[Path, datetime | None]] = []
    skipped_date = skipped_undated = 0
    filtering = start is not None or end is not None
    wm_resolved = watermark.resolve()

    for path in sorted(it):
        if not path.is_file() or path.suffix.lower() not in extensions:
            continue
        # Never composite the watermark onto itself, or onto a previous output.
        if path.resolve() == wm_resolved:
            continue
        ts = parse_timestamp(path.name)
        if filtering:
            if ts is None:
                skipped_undated += 1
                continue
            if (start and ts < start) or (end and ts > end):
                skipped_date += 1
                continue
        matched.append((path, ts))
    return matched, skipped_date, skipped_undated


# ---------------------------------------------------------------------------
# Compositing
# ---------------------------------------------------------------------------


def prepare_watermark(path: Path, opacity: float) -> Image.Image:
    """Load the watermark as RGBA, applying a uniform opacity multiplier."""
    wm = Image.open(path).convert("RGBA")
    if opacity < 100:
        alpha = wm.getchannel("A").point(lambda a: round(a * opacity / 100))
        wm.putalpha(alpha)
    return wm


def resize_by_percent(im: Image.Image, percent: float | None) -> Image.Image:
    """Scale an image to `percent` of its own current size. None means leave it alone.

    Nothing is ever resized implicitly: resampling softens pixels, so it only happens
    when explicitly asked for.
    """
    if percent is None or percent == 100:
        return im
    w, h = im.size
    return im.resize((max(1, round(w * percent / 100)), max(1, round(h * percent / 100))), Image.LANCZOS)


def corner_position(
    orientation: str, base_size: tuple[int, int], wm_size: tuple[int, int], margin: int
) -> tuple[int, int]:
    """Top-left pixel for the watermark. margin=0 sits flush against the corner."""
    base_w, base_h = base_size
    wm_w, wm_h = wm_size
    left = margin
    top = margin
    right = base_w - wm_w - margin
    bottom = base_h - wm_h - margin
    return {
        "top-left": (left, top),
        "top-right": (right, top),
        "bottom-left": (left, bottom),
        "bottom-right": (right, bottom),
    }[orientation]


def apply_watermark(
    src: Path,
    dest: Path,
    wm: Image.Image,
    *,
    orientation: str,
    scale_image: float | None,
    scale_watermark: float | None,
    margin: int,
    quality: int | str,
) -> tuple[tuple[int, int], bool]:
    """Composite and save. Returns (output size, watermark_was_cropped)."""
    with Image.open(src) as opened:
        src_is_jpeg = opened.format == "JPEG"
        qtables = getattr(opened, "quantization", None) if src_is_jpeg else None
        try:
            subsampling = JpegImagePlugin.get_sampling(opened) if src_is_jpeg else -1
        except Exception:
            subsampling = -1
        icc = opened.info.get("icc_profile")
        progressive = bool(opened.info.get("progressive") or opened.info.get("progression"))

        # Honour EXIF rotation first, otherwise "bottom-right" lands in a corner the
        # viewer does not see as bottom-right. exif_transpose clears the now-stale
        # orientation tag, so the exif we carry over will not rotate it a second time.
        base = ImageOps.exif_transpose(opened)
        exif = base.info.get("exif")
        base_rgba = resize_by_percent(base.convert("RGBA"), scale_image)

        sized = resize_by_percent(wm, scale_watermark)
        pos = corner_position(orientation, base_rgba.size, sized.size, margin)
        oversized = sized.width > base_rgba.width or sized.height > base_rgba.height

        layer = Image.new("RGBA", base_rgba.size, (0, 0, 0, 0))
        layer.paste(sized, pos, sized)
        out = Image.alpha_composite(base_rgba, layer)

        # Carry the colour profile across — dropping an ICC profile visibly shifts
        # colours on wide-gamut originals.
        save_kwargs: dict = {}
        if icc:
            save_kwargs["icc_profile"] = icc
        if exif:
            save_kwargs["exif"] = exif

        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.suffix.lower() in (".jpg", ".jpeg"):
            if quality == "keep" and qtables:
                # Re-use the source's quantization tables: the areas we did not touch
                # re-encode to (near) the same bytes, so repeated runs do not compound
                # generational loss and the file does not balloon.
                save_kwargs["qtables"] = qtables
                save_kwargs["subsampling"] = subsampling
            else:
                save_kwargs["quality"] = 95 if quality == "keep" else int(quality)
                save_kwargs["subsampling"] = 0  # 4:4:4, no chroma loss
            if progressive:
                save_kwargs["progressive"] = True
            save_kwargs["optimize"] = True
            out.convert("RGB").save(dest, **save_kwargs)
        else:
            out.save(dest, **save_kwargs)
        return out.size, oversized


# ---------------------------------------------------------------------------
# Output paths
# ---------------------------------------------------------------------------


def destination_for(src: Path, folder: Path, args: argparse.Namespace) -> Path:
    if args.in_place:
        return src
    if args.output_folder:
        return Path(args.output_folder) / src.relative_to(folder)
    return src.with_name(f"{src.stem}{args.suffix}{src.suffix}")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


EXAMPLES = """\
Examples:
  # Every jpg/png in a folder, watermark flush to the bottom-right
  watermark.py --folder posts/old --watermark logo.png --orientation bottom-right

  # Preview first — nothing is written
  watermark.py --folder posts/old --watermark logo.png --orientation top-left --dry-run

  # Walk per-channel subfolders
  watermark.py --folder posts/old --recursive --watermark logo.png \\
      --orientation bottom-right

  # Halve the watermark; the image itself is untouched
  watermark.py --folder posts/old --watermark logo.png --orientation bottom-right \\
      --scale-watermark 50

  # Halve the image too (both scales are independent, both off by default)
  watermark.py --folder posts/old --watermark logo.png --orientation bottom-right \\
      --scale 50 --scale-watermark 50

  # Only images from a single day (filename timestamps, UTC)
  watermark.py --folder posts/old --watermark logo.png --orientation top-right \\
      --start 2026-08-14 --end 2026-08-14

  # Everything from 2026 onward, semi-transparent, 24px off the corner
  watermark.py --folder posts/old --recursive --watermark logo.png \\
      --orientation bottom-left --start 2026-01-01 --opacity 60 --margin 24

  # Force a JPEG quality instead of re-using the source's own tables
  watermark.py --folder posts/old --watermark logo.png --orientation top-left --quality 92

  # Restrict the file types (case-insensitive, dots optional)
  watermark.py --folder posts/old --watermark logo.png --orientation top-left \\
      --files jpg,jpeg,webp

  # Mirror the results into a separate tree instead of writing alongside
  watermark.py --folder posts/old --recursive --watermark logo.png \\
      --orientation bottom-right --output-folder posts/watermarked

  # Overwrite the originals (destructive — back up first)
  watermark.py --folder posts/old --watermark logo.png --orientation bottom-right --in-place

Filename timestamps:
  --start/--end match the timestamp encoded in each filename, not the file's mtime.
  Recognised: 20260814_1315, 20260814_131500, 20260814, 2026-08-14_13-15,
  2026-08-14. Trailing parts are ignored, so 20260814_1315_2.jpg matches. Values are
  treated as UTC, which is what `buffer_post.py download` writes. A bare date snaps to
  the start of the day for --start and the end of it for --end, so
  `--start 2026-08-14 --end 2026-08-14` covers exactly that day. Files with no
  recognisable timestamp are skipped while a date filter is active, and reported.
"""


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="watermark.py",
        description=(
            "Composite a PNG watermark onto images in a folder.\n\n"
            "Nothing is resized unless you ask: the image keeps its exact dimensions and the\n"
            "watermark PNG is used at its native size. --scale resizes the image, and\n"
            "--scale-watermark resizes the watermark; they are independent.\n\n"
            "By default nothing is overwritten: each result is written next to its source\n"
            "with a suffix (photo.jpg -> photo_wm.jpg). Use --output-folder to mirror the\n"
            "results into a separate tree, or --in-place to overwrite the originals."
        ),
        epilog=EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--folder", required=True, help="Folder holding the images to process")
    p.add_argument("--recursive", action="store_true", help="Also process subfolders (default: top level only)")
    p.add_argument("--watermark", required=True, metavar="PNG", help="PNG file to composite on top; transparency is respected")
    p.add_argument("--orientation", required=True, choices=ORIENTATIONS, help="Corner to place the watermark in, flush unless --margin is set")
    p.add_argument("--start", type=_start_type, metavar="DATE", help="Earliest filename timestamp to process; a bare date means 00:00:00 (default: no lower bound)")
    p.add_argument("--end", type=_end_type, metavar="DATE", help="Latest filename timestamp to process; a bare date means 23:59:59 (default: no upper bound)")
    p.add_argument("--files", default=DEFAULT_EXTENSIONS, metavar="CSV", help=f"Comma-separated extensions to process, case-insensitive (default: {DEFAULT_EXTENSIONS})")
    p.add_argument("--scale", type=_percent_type, metavar="PCT", help="Resize the IMAGE to this percentage of its original size (default: no resizing — originals keep their exact dimensions)")
    p.add_argument("--scale-watermark", type=_percent_type, metavar="PCT", help="Resize the WATERMARK to this percentage of its own native size (default: no resizing — the PNG is used as-is)")
    p.add_argument("--opacity", type=_opacity_type, default=100.0, metavar="PCT", help="Watermark opacity, 0-100 (default: 100)")
    p.add_argument("--margin", type=int, default=0, metavar="PX", help="Gap between the watermark and the corner in pixels (default: 0, flush)")
    p.add_argument("--output-folder", metavar="DIR", help="Mirror results into this folder, preserving subfolder structure (default: write next to each source)")
    p.add_argument("--suffix", default="_wm", help="Suffix for results written next to the source (default: _wm)")
    p.add_argument("--in-place", action="store_true", help="Overwrite the original files — destructive, cannot be combined with --output-folder")
    p.add_argument("--quality", type=_quality_type, default="keep", metavar="N", help="JPEG quality: 'keep' re-uses the source's own tables so untouched areas are not re-compressed, or 1-95 to force a level (default: keep)")
    p.add_argument("--force", action="store_true", help="Overwrite results that already exist (default: skip them)")
    p.add_argument("--dry-run", action="store_true", help="List what would be written without touching disk")
    return p


def main() -> None:
    args = build_parser().parse_args()

    folder = Path(args.folder)
    if not folder.is_dir():
        print(f"Error: --folder is not a directory: {folder}", file=sys.stderr)
        sys.exit(1)

    wm_path = Path(args.watermark)
    if not wm_path.is_file():
        print(f"Error: --watermark file not found: {wm_path}", file=sys.stderr)
        sys.exit(1)
    if wm_path.suffix.lower() != ".png":
        print(f"Error: --watermark must be a .png file, got: {wm_path.name}", file=sys.stderr)
        sys.exit(1)

    if args.in_place and args.output_folder:
        print("Error: --in-place cannot be combined with --output-folder.", file=sys.stderr)
        sys.exit(1)
    if args.start and args.end and args.start > args.end:
        print("Error: --start is after --end.", file=sys.stderr)
        sys.exit(1)
    if args.margin < 0:
        print("Error: --margin cannot be negative.", file=sys.stderr)
        sys.exit(1)
    if not args.in_place and not args.output_folder and not args.suffix:
        print("Error: --suffix cannot be empty unless --in-place or --output-folder is used.", file=sys.stderr)
        sys.exit(1)

    extensions = normalise_extensions(args.files)
    files, skipped_date, skipped_undated = collect_files(
        folder, extensions,
        recursive=args.recursive, start=args.start, end=args.end, watermark=wm_path,
    )

    # An earlier run's output is a valid input by extension; leave it alone.
    if not args.in_place and not args.output_folder:
        files = [(p, ts) for p, ts in files if not p.stem.endswith(args.suffix)]

    if not files:
        detail = []
        if skipped_date:
            detail.append(f"{skipped_date} outside the date range")
        if skipped_undated:
            detail.append(f"{skipped_undated} without a filename timestamp")
        suffix = f" ({', '.join(detail)})" if detail else ""
        print(f"No matching files in {folder}{suffix}.")
        return

    jobs = [(src, destination_for(src, folder, args)) for src, _ in files]
    mode = "in place" if args.in_place else (f"into {args.output_folder}/" if args.output_folder else f"alongside with '{args.suffix}'")

    if args.dry_run:
        print(f"DRY RUN — {len(jobs)} file(s), writing {mode} (force={args.force})")
        for src, dest in jobs:
            exists = dest.exists() and not args.in_place
            tag = "[overwrite]" if exists and args.force else ("[skip]" if exists else "[write]")
            print(f"  {tag} {src}  ->  {dest}")
        if skipped_date:
            print(f"\n{skipped_date} file(s) outside the date range.")
        if skipped_undated:
            print(f"{skipped_undated} file(s) skipped — no timestamp in the filename.")
        return

    wm = prepare_watermark(wm_path, args.opacity)
    if args.scale_watermark and args.scale_watermark > 100:
        print(
            f"Warning: --scale-watermark {args.scale_watermark:g} enlarges the {wm.size[0]}x{wm.size[1]}px "
            "watermark past its native size, which softens it. Use a larger source PNG for a crisp result.",
            file=sys.stderr,
        )

    print(f"Watermarking {len(jobs)} file(s) {mode}, {args.orientation} (force={args.force})", flush=True)
    written = skipped = failed = oversized_n = 0
    width = len(str(len(jobs)))
    for i, (src, dest) in enumerate(jobs, 1):
        if dest.exists() and not args.force and not args.in_place:
            skipped += 1
            print(f"  [{i:>{width}}/{len(jobs)}] {dest.name}  (exists, skipped)", flush=True)
            continue
        try:
            size, oversized = apply_watermark(
                src, dest, wm,
                orientation=args.orientation,
                scale_image=args.scale, scale_watermark=args.scale_watermark,
                margin=args.margin, quality=args.quality,
            )
        except (OSError, ValueError) as exc:
            print(f"  [{i:>{width}}/{len(jobs)}] {src.name}  FAILED: {exc}", file=sys.stderr, flush=True)
            failed += 1
            continue
        written += 1
        if oversized:
            oversized_n += 1
        note = "  [watermark bigger than the image — cropped]" if oversized else ""
        print(f"  [{i:>{width}}/{len(jobs)}] {dest.name}  ({size[0]}x{size[1]}){note}", flush=True)

    summary = f"Done. Wrote {written}, skipped {skipped}"
    if failed:
        summary += f", {failed} failed"
    if oversized_n:
        summary += (f"; {oversized_n} had a watermark bigger than the image and were cropped"
                    f" — use --scale-watermark to shrink it")
    if skipped_date:
        summary += f"; {skipped_date} outside the date range"
    if skipped_undated:
        summary += f"; {skipped_undated} without a filename timestamp"
    print(summary)
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
