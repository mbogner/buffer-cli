#!/usr/bin/env python3
"""One-off: replace the image on every future post of one Buffer channel.

Buffer has no upload endpoint, so each local file is pushed to a public host first
(see buffer_post.upload_image) and the resulting URL handed to editPost.

Every mutation is gated behind --confirm, and the pre-edit asset URLs are written to a
manifest first so the whole run can be reversed with --restore.
"""

import argparse
import json
import re
import sys
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

import buffer_post as bp

DEFAULT_CHANNEL = "Manuel Bogner:linkedin"
DEFAULT_FOLDER = "posts/old/manuel-bogner-linkedin"
DEFAULT_MANIFEST = "sync-manifest.json"
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".gif", ".webp")


# ---------------------------------------------------------------------------
# Mapping
# ---------------------------------------------------------------------------


def stem_for(due_at: str) -> str:
    """Buffer dueAt -> the yyyymmdd_HHMM stem `download` writes."""
    dt = datetime.fromisoformat(due_at.replace("Z", "+00:00")).astimezone(timezone.utc)
    return dt.strftime("%Y%m%d_%H%M")


def md_id_for(folder: Path, stem: str) -> str | None:
    """Post id recorded in the sibling markdown frontmatter, if present."""
    md = folder / f"{stem}.md"
    if not md.exists():
        return None
    m = re.search(r"^id:\s*(\S+)\s*$", md.read_text(), re.MULTILINE)
    return m.group(1) if m else None


def images_for(folder: Path, stem: str) -> list[Path]:
    """Local images belonging to this post, in carousel order (_1, _2, ...)."""
    return sorted(
        (p for p in folder.iterdir()
         if p.is_file() and p.suffix.lower() in IMAGE_EXTS and p.stem.startswith(f"{stem}_")),
        key=lambda p: p.name,
    )


def build_plan(posts: list[dict], folder: Path, channel_id: str) -> tuple[list[dict], list[str]]:
    """Pair each live post with its local image(s). Returns (rows, problems).

    Anything ambiguous is reported rather than guessed at: a wrong pairing would put the
    wrong picture on a scheduled post.
    """
    rows: list[dict] = []
    problems: list[str] = []
    for p in posts:
        pid, due = p["id"], p.get("dueAt")
        if p.get("channelId") != channel_id:
            problems.append(f"{pid}: belongs to another channel ({p.get('channelId')}) — skipped")
            continue
        if not due:
            problems.append(f"{pid}: no dueAt, cannot derive a filename — skipped")
            continue
        stem = stem_for(due)
        local = images_for(folder, stem)
        if not local:
            problems.append(f"{stem} ({pid}): no local image — skipped")
            continue
        md_id = md_id_for(folder, stem)
        if md_id and md_id != pid:
            problems.append(f"{stem}: markdown id {md_id} != live id {pid} — skipped")
            continue
        current = [a.get("source") for a in (p.get("assets") or []) if a.get("source")]
        if len(local) != len(current):
            problems.append(
                f"{stem} ({pid}): {len(current)} asset(s) live but {len(local)} local — skipped"
            )
            continue
        rows.append({
            "id": pid,
            "dueAt": due,
            "stem": stem,
            "text": p.get("text") or "",
            "tag_ids": [t["id"] for t in (p.get("tags") or []) if t.get("id")],
            "local_files": [str(f) for f in local],
            "current_asset_urls": current,
        })
    return rows, problems


# ---------------------------------------------------------------------------
# Applying
# ---------------------------------------------------------------------------


def edit_images(row: dict, image_urls: list[str]) -> dict:
    """Point one post at new image URLs, leaving text, schedule and tags alone."""
    return bp.update_post(
        row["id"],
        text=row["text"],
        mode="customScheduled" if row["dueAt"] else "addToQueue",
        due_at=row["dueAt"],
        tag_ids=row["tag_ids"] or None,
        image_urls=image_urls,
    )


def public_urls(row: dict, template: str | None) -> list[str]:
    """Public URL per local file.

    With --url-template the file is assumed to be hosted already and only its name is
    used; otherwise it is uploaded via buffer_post.upload_image.
    """
    if template:
        return [template.replace("{name}", urllib.parse.quote(Path(f).name))
                for f in row["local_files"]]
    return [bp.upload_image(f) for f in row["local_files"]]


def run_sync(rows: list[dict], args: argparse.Namespace) -> int:
    failures = 0
    width = len(str(len(rows)))
    for i, row in enumerate(rows, 1):
        label = f"[{i:>{width}}/{len(rows)}] {row['stem']}"
        try:
            urls = public_urls(row, args.url_template)
        except SystemExit:
            print(f"{label}  UPLOAD FAILED — skipped", file=sys.stderr, flush=True)
            failures += 1
            continue
        result = edit_images(row, urls)
        if "post" in result:
            print(f"{label}  ok -> {urls[0]}", flush=True)
        else:
            print(f"{label}  EDIT FAILED: {result.get('message', result)}", file=sys.stderr, flush=True)
            failures += 1
        if i < len(rows) and args.pause:
            time.sleep(args.pause)
    return failures


def run_restore(manifest: list[dict], args: argparse.Namespace) -> int:
    failures = 0
    width = len(str(len(manifest)))
    for i, row in enumerate(manifest, 1):
        label = f"[{i:>{width}}/{len(manifest)}] {row['stem']}"
        result = edit_images(row, row["current_asset_urls"])
        if "post" in result:
            print(f"{label}  restored", flush=True)
        else:
            print(f"{label}  RESTORE FAILED: {result.get('message', result)}", file=sys.stderr, flush=True)
            failures += 1
        if i < len(manifest) and args.pause:
            time.sleep(args.pause)
    return failures


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="sync_images.py",
        description=(
            "Replace the image on every future (scheduled) post of one channel with the\n"
            "matching local file, pairing them by the yyyymmdd_HHMM timestamp that\n"
            "`buffer_post.py download` writes into filenames.\n\n"
            "Nothing is sent without --confirm. The pre-edit asset URLs are saved to a\n"
            "manifest so the run can be undone with --restore."
        ),
        epilog=(
            "Examples:\n"
            "  # See the pairing, send nothing\n"
            "  sync_images.py --dry-run\n\n"
            "  # Pilot the single furthest-out post, then inspect what Buffer stored\n"
            "  sync_images.py --limit 1 --confirm\n\n"
            "  # The rest, paced to stay inside the 100-per-15-minutes window\n"
            "  sync_images.py --confirm --pause 10\n\n"
            "  # Undo everything the manifest recorded\n"
            "  sync_images.py --restore sync-manifest.json --confirm\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--channel", default=DEFAULT_CHANNEL, help=f"Channel name:service (default: {DEFAULT_CHANNEL})")
    p.add_argument("--folder", default=DEFAULT_FOLDER, help=f"Folder with the local images (default: {DEFAULT_FOLDER})")
    p.add_argument("--manifest", default=DEFAULT_MANIFEST, help=f"Where to write the rollback manifest (default: {DEFAULT_MANIFEST})")
    p.add_argument("--limit", type=int, metavar="N", help="Only process the N posts furthest in the future — use 1 to pilot")
    p.add_argument("--pause", type=float, default=10.0, metavar="SECS", help="Seconds between posts (default: 10)")
    p.add_argument("--url-template", metavar="URL", help="Public URL pattern for already-hosted files; '{name}' is replaced by the (URL-encoded) filename. Skips uploading entirely.")
    p.add_argument("--dry-run", action="store_true", help="Print the pairing and exit without uploading or editing")
    p.add_argument("--confirm", action="store_true", help="Required to actually upload and edit; without it this is a dry run")
    p.add_argument("--restore", metavar="MANIFEST", help="Undo: point every post in this manifest back at its recorded asset URL")
    return p


def main() -> None:
    args = build_parser().parse_args()
    bp.require_api_key()

    # --- restore -----------------------------------------------------------
    if args.restore:
        manifest = json.loads(Path(args.restore).read_text())
        print(f"Restore: {len(manifest)} post(s) from {args.restore}")
        for row in manifest[:5]:
            print(f"  {row['stem']} -> {row['current_asset_urls'][0][:80]}...")
        if not args.confirm:
            print("\nDry run. Re-run with --confirm to send these edits.")
            return
        failures = run_restore(manifest, args)
        print(f"Done. {len(manifest) - failures} restored, {failures} failed")
        sys.exit(1 if failures else 0)

    folder = Path(args.folder)
    if not folder.is_dir():
        print(f"Error: --folder is not a directory: {folder}", file=sys.stderr)
        sys.exit(1)

    org_id = bp.get_organization_id()
    channels = bp.fetch_channels(org_id)
    channel = bp.resolve_channel(args.channel, channels)
    ch_name = channel.get("displayName") or channel.get("name")
    print(f"Channel: {ch_name} ({channel.get('service')})  {channel['id']}")

    posts = bp.fetch_posts_filtered(
        org_id, status=["scheduled"], channel_ids=[channel["id"]], fetch_all=True
    )
    posts.sort(key=lambda p: p.get("dueAt") or "")
    print(f"Scheduled posts on this channel: {len(posts)}")

    rows, problems = build_plan(posts, folder, channel["id"])
    if problems:
        print(f"\n{len(problems)} post(s) will be skipped:")
        for line in problems:
            print(f"  ! {line}")

    if args.limit:
        rows = rows[-args.limit:]  # furthest in the future first — safest to pilot

    if not rows:
        print("\nNothing to do.")
        return

    if args.url_template:
        print(f"\nHosting: --url-template (no upload)\n  {args.url_template}")

    print(f"\n{len(rows)} post(s) to update:")
    for row in rows:
        src = Path(row["local_files"][0])
        stat = src.stat()
        mtime = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M")
        print(f"  {row['dueAt'][:16]}  {row['id']}  <- {src.name}  ({stat.st_size / 1024:.0f} KB, modified {mtime})")

    Path(args.manifest).write_text(json.dumps(rows, indent=2))
    print(f"\nRollback manifest written: {args.manifest}")

    if args.dry_run or not args.confirm:
        print("Dry run — nothing uploaded or edited. Re-run with --confirm to apply.")
        return

    print(f"\nUploading and editing {len(rows)} post(s), {args.pause:g}s apart...")
    failures = run_sync(rows, args)
    print(f"Done. {len(rows) - failures} updated, {failures} failed")
    quota = bp.rate_limit_summary()
    if quota:
        print(quota)
    if failures:
        sys.exit(1)


if __name__ == "__main__":
    main()
