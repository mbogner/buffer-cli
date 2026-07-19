#!/usr/bin/env python3
"""Buffer CLI — create and schedule posts via the Buffer GraphQL API."""

import argparse
import json as json_mod
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from dotenv import load_dotenv

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

load_dotenv()

API_KEY = os.getenv("BUFFER_API_KEY")
API_URL = os.getenv("BUFFER_API_URL", "https://api.buffer.com")

DAY_ORDER = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
DAY_INDEX = {d: i for i, d in enumerate(DAY_ORDER)}


def require_api_key():
    if not API_KEY:
        print(
            "Error: BUFFER_API_KEY not set.\n"
            "Create a token at https://publish.buffer.com/settings/api\n"
            "Then add it to .env:\n  BUFFER_API_KEY=your_token_here",
            file=sys.stderr,
        )
        sys.exit(1)


# ---------------------------------------------------------------------------
# GraphQL transport
# ---------------------------------------------------------------------------


def graphql_request(query: str, variables: dict | None = None) -> dict:
    """Execute a GraphQL request with rate-limit retry."""
    require_api_key()
    headers = {
        "Authorization": f"Bearer {API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {"query": query}
    if variables:
        payload["variables"] = variables

    max_retries = 3
    for attempt in range(max_retries + 1):
        try:
            resp = requests.post(API_URL, json=payload, headers=headers, timeout=30)
        except requests.ConnectionError:
            print("Error: Could not connect to Buffer API. Check your network.", file=sys.stderr)
            sys.exit(1)
        except requests.Timeout:
            print("Error: Request to Buffer API timed out.", file=sys.stderr)
            sys.exit(1)

        if resp.status_code == 429:
            retry_after = int(resp.headers.get("retryAfter", resp.headers.get("Retry-After", 15)))
            if attempt < max_retries:
                print(f"Rate limited. Retrying in {retry_after}s...", file=sys.stderr)
                time.sleep(retry_after)
                continue
            print("Error: Rate limit exceeded. Try again later.", file=sys.stderr)
            sys.exit(1)

        if resp.status_code in (401, 403):
            print(
                "Error: Invalid or expired API token.\n"
                "Regenerate at https://publish.buffer.com/settings/api",
                file=sys.stderr,
            )
            sys.exit(1)

        if resp.status_code != 200:
            print(f"Error: HTTP {resp.status_code} — {resp.text[:300]}", file=sys.stderr)
            sys.exit(1)

        body = resp.json()
        if "errors" in body:
            msgs = "; ".join(e.get("message", str(e)) for e in body["errors"])
            print(f"GraphQL error: {msgs}", file=sys.stderr)
            sys.exit(1)

        return body.get("data", {})

    # Should not reach here
    sys.exit(1)


# ---------------------------------------------------------------------------
# Data helpers
# ---------------------------------------------------------------------------


_cached_org_id: str | None = None


def get_organization_id() -> str:
    """Return the org ID to use (cached after first call).

    Priority: BUFFER_ORG_ID env var > first org that has channels > first org.
    """
    global _cached_org_id
    if _cached_org_id:
        return _cached_org_id

    env_org = os.getenv("BUFFER_ORG_ID")
    if env_org:
        _cached_org_id = env_org
        return env_org

    data = graphql_request(
        """
        query GetOrganizations {
            account {
                organizations { id name }
            }
        }
        """
    )
    orgs = data.get("account", {}).get("organizations", [])
    if not orgs:
        print("Error: No organizations found for this account.", file=sys.stderr)
        sys.exit(1)
    if len(orgs) == 1:
        _cached_org_id = orgs[0]["id"]
        return _cached_org_id

    # Multiple orgs — pick the first one that has channels
    for org in orgs:
        chs = fetch_channels(org["id"])
        if chs:
            _cached_org_id = org["id"]
            return _cached_org_id
    _cached_org_id = orgs[0]["id"]
    return _cached_org_id


def fetch_channels(org_id: str) -> list[dict]:
    data = graphql_request(
        """
        query GetChannels($input: ChannelsInput!) {
            channels(input: $input) {
                id
                name
                displayName
                service
                isQueuePaused
                postingSchedule { day times paused }
            }
        }
        """,
        {"input": {"organizationId": org_id}},
    )
    return data.get("channels", [])


def resolve_channel(identifier: str, channels: list[dict]) -> dict:
    """Find a channel by ID, name, displayName, or name:service (case-insensitive)."""
    # Support "name:service" disambiguation (e.g. "TheName:linkedin")
    if ":" in identifier:
        name_part, svc_part = identifier.rsplit(":", 1)
        name_low, svc_low = name_part.lower(), svc_part.lower()
        for ch in channels:
            if ch.get("service", "").lower() == svc_low and (
                ch.get("name", "").lower() == name_low or ch.get("displayName", "").lower() == name_low
            ):
                return ch

    low = identifier.lower()
    for ch in channels:
        if ch["id"] == identifier:
            return ch
        if ch.get("name", "").lower() == low or ch.get("displayName", "").lower() == low:
            return ch
    names = ", ".join(f'{c["displayName"]}:{c["service"]}' for c in channels)
    print(f"Error: Channel '{identifier}' not found.\nAvailable: {names}", file=sys.stderr)
    sys.exit(1)


def fetch_tags_from_posts(org_id: str) -> list[dict]:
    """Collect unique tags from recent posts (scheduled + sent)."""
    tags_by_id: dict[str, dict] = {}
    for status in ("scheduled", "sent"):
        data = graphql_request(
            """
            query GetPostsWithTags($input: PostsInput!, $first: Int) {
                posts(input: $input, first: $first) {
                    edges {
                        node {
                            tags { id name color }
                        }
                    }
                }
            }
            """,
            {
                "input": {
                    "organizationId": org_id,
                    "filter": {"status": [status]},
                },
                "first": 100,
            },
        )
        for edge in data.get("posts", {}).get("edges", []):
            for tag in edge.get("node", {}).get("tags", []):
                tags_by_id[tag["id"]] = tag
    return sorted(tags_by_id.values(), key=lambda t: t.get("name", "").lower())


def resolve_tag_ids(tag_input: str, known_tags: list[dict]) -> list[str]:
    """Resolve comma-separated tag names/IDs to a list of tag IDs."""
    resolved = []
    for raw in (t.strip() for t in tag_input.split(",")):
        if not raw:
            continue
        low = raw.lower()
        match = next(
            (t for t in known_tags if t["id"] == raw or t.get("name", "").lower() == low),
            None,
        )
        if match:
            resolved.append(match["id"])
        else:
            # Accept raw value as a tag ID fallback
            print(f"Warning: Tag '{raw}' not found in recent posts. Using as raw ID.", file=sys.stderr)
            resolved.append(raw)
    return resolved


def fetch_scheduled_posts(org_id: str, channel_id: str | None = None) -> list[dict]:
    filt: dict = {"status": ["scheduled"]}
    if channel_id:
        filt["channelIds"] = [channel_id]
    data = graphql_request(
        """
        query GetScheduledPosts($input: PostsInput!, $first: Int) {
            posts(input: $input, first: $first) {
                edges {
                    node { id text dueAt channelId }
                }
            }
        }
        """,
        {
            "input": {"organizationId": org_id, "filter": filt},
            "first": 100,
        },
    )
    return [e["node"] for e in data.get("posts", {}).get("edges", [])]


def fetch_post_by_id(post_id: str) -> dict | None:
    """Look up a single post node by ID. Returns None if not found."""
    data = graphql_request(
        """
        query GetPost($input: PostInput!) {
            post(input: $input) {
                id
                text
                status
                dueAt
                sentAt
                channelId
                tags { id name }
                assets { id type mimeType source thumbnail }
            }
        }
        """,
        {"input": {"id": post_id}},
    )
    return data.get("post")


def fetch_posts_filtered(
    org_id: str,
    *,
    status: list[str] | None = None,
    channel_id: str | None = None,
    start: str | None = None,
    end: str | None = None,
    sort: str | None = None,
    limit: int | None = None,
    fetch_all: bool = False,
) -> list[dict]:
    """Paginated posts query — returns full node dicts including assets."""
    filt: dict = {}
    if status:
        filt["status"] = status
    if channel_id:
        filt["channelIds"] = [channel_id]
    if start or end:
        due_at: dict = {}
        if start:
            due_at["start"] = start
        if end:
            due_at["end"] = end
        filt["dueAt"] = due_at

    results: list[dict] = []
    cursor: str | None = None
    while True:
        if fetch_all:
            batch = 100
        else:
            remaining = (limit or 0) - len(results)
            if remaining <= 0:
                break
            batch = min(remaining, 100)
        variables: dict = {
            "input": {"organizationId": org_id},
            "first": batch,
        }
        if filt:
            variables["input"]["filter"] = filt
        if sort:
            field, _, direction = sort.partition(":")
            variables["input"]["sort"] = [{"field": field, "direction": direction or "desc"}]
        if cursor:
            variables["after"] = cursor

        data = graphql_request(
            """
            query GetPosts($input: PostsInput!, $first: Int, $after: String) {
                posts(input: $input, first: $first, after: $after) {
                    edges {
                        node {
                            id
                            text
                            status
                            dueAt
                            sentAt
                            channelId
                            tags { name }
                            assets { id type mimeType source thumbnail }
                        }
                    }
                    pageInfo {
                        hasNextPage
                        endCursor
                    }
                }
            }
            """,
            variables,
        )
        posts_data = data.get("posts", {})
        edges = posts_data.get("edges", [])
        results.extend(e["node"] for e in edges)
        page_info = posts_data.get("pageInfo", {})
        if not page_info.get("hasNextPage"):
            break
        cursor = page_info.get("endCursor")
        if not cursor:
            break
    return results


def compute_free_slots(
    posting_schedule: list[dict],
    scheduled_posts: list[dict],
    days: int = 14,
    max_slots: int = 20,
) -> list[datetime]:
    """Generate upcoming free posting slots."""
    # Build set of already-booked times (truncated to minute)
    booked = set()
    for p in scheduled_posts:
        if p.get("dueAt"):
            try:
                dt = datetime.fromisoformat(p["dueAt"].replace("Z", "+00:00"))
                booked.add(dt.strftime("%Y-%m-%d %H:%M"))
            except ValueError:
                pass

    # Build day→times map from schedule
    day_times: dict[int, list[str]] = {}
    for slot in posting_schedule:
        if slot.get("paused"):
            continue
        idx = DAY_INDEX.get(slot["day"])
        if idx is not None:
            day_times[idx] = sorted(slot.get("times", []))

    now = datetime.now(timezone.utc)
    free: list[datetime] = []
    for offset in range(days):
        day = now.date() + timedelta(days=offset)
        weekday = day.weekday()  # Monday=0
        for t in day_times.get(weekday, []):
            h, m = int(t[:2]), int(t[3:5])
            slot_dt = datetime(day.year, day.month, day.day, h, m, tzinfo=timezone.utc)
            if slot_dt <= now:
                continue
            key = slot_dt.strftime("%Y-%m-%d %H:%M")
            if key not in booked:
                free.append(slot_dt)
                if len(free) >= max_slots:
                    return free
    return free


def upload_image(image_path: str) -> str:
    """Upload a local image file and return its public URL.

    If image_path is already a URL, return it as-is.
    Local files are uploaded to 0x0.st.
    """
    if image_path.startswith("http://") or image_path.startswith("https://"):
        return image_path

    path = Path(image_path)
    if not path.exists():
        print(f"Error: Image file not found: {image_path}", file=sys.stderr)
        sys.exit(1)

    allowed = {".jpg", ".jpeg", ".png", ".gif", ".webp"}
    if path.suffix.lower() not in allowed:
        print(f"Error: Unsupported image format '{path.suffix}'. Use: {', '.join(allowed)}", file=sys.stderr)
        sys.exit(1)

    print(f"Uploading {path.name}...", file=sys.stderr)
    try:
        with open(path, "rb") as f:
            resp = requests.post("https://0x0.st", files={"file": (path.name, f)}, timeout=60)
        if resp.status_code != 200:
            print(
                f"Error: Image upload failed (HTTP {resp.status_code}).\n"
                "Try passing a public URL with --image instead.",
                file=sys.stderr,
            )
            sys.exit(1)
        url = resp.text.strip()
        print(f"Uploaded: {url}", file=sys.stderr)
        return url
    except requests.RequestException as exc:
        print(f"Error: Image upload failed: {exc}\nTry passing a public URL with --image instead.", file=sys.stderr)
        sys.exit(1)


def create_post(
    channel_id: str,
    text: str,
    mode: str = "addToQueue",
    due_at: str | None = None,
    tag_ids: list[str] | None = None,
    image_urls: list[str] | None = None,
    video_url: str | None = None,
) -> dict:
    """Create a post via the Buffer GraphQL API."""
    input_obj: dict = {
        "channelId": channel_id,
        "text": text,
        "schedulingType": "automatic",
        "mode": mode,
    }
    if due_at:
        input_obj["dueAt"] = due_at
    if tag_ids:
        input_obj["tagIds"] = tag_ids
    assets: dict = {}
    if image_urls:
        assets["images"] = [{"url": u} for u in image_urls]
    if video_url:
        assets["videos"] = [{"url": video_url}]
    if assets:
        input_obj["assets"] = assets

    data = graphql_request(
        """
        mutation CreatePost($input: CreatePostInput!) {
            createPost(input: $input) {
                ... on PostActionSuccess {
                    post { id text dueAt }
                }
                ... on MutationError {
                    message
                }
            }
        }
        """,
        {"input": input_obj},
    )
    return data.get("createPost", {})


def update_post(
    post_id: str,
    *,
    text: str,
    mode: str,
    scheduling_type: str = "automatic",
    due_at: str | None = None,
    tag_ids: list[str] | None = None,
    image_urls: list[str] | None = None,
) -> dict:
    """Edit an existing post via the editPost mutation.

    Returns {'post': ...} on success, otherwise {'message': str} for any error variant.
    """
    input_obj: dict = {
        "id": post_id,
        "schedulingType": scheduling_type,
        "mode": mode,
        "text": text,
    }
    if due_at:
        input_obj["dueAt"] = due_at
    if tag_ids is not None:
        input_obj["tagIds"] = tag_ids
    if image_urls is not None:
        input_obj["assets"] = [{"image": {"url": u}} for u in image_urls]

    data = graphql_request(
        """
        mutation EditPost($input: EditPostInput!) {
            editPost(input: $input) {
                ... on PostActionSuccess { post { id text dueAt status } }
                ... on NotFoundError { message }
                ... on UnauthorizedError { message }
                ... on UnexpectedError { message }
                ... on InvalidInputError { message }
                ... on LimitReachedError { message }
                ... on RestProxyError { message code }
            }
        }
        """,
        {"input": input_obj},
    )
    return data.get("editPost", {})


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


def cmd_channels(args: argparse.Namespace) -> None:
    org_id = get_organization_id()
    channels = fetch_channels(org_id)
    if not channels:
        print("[]" if args.json else "No channels found.")
        return

    if args.json:
        print(json_mod.dumps([{"id": c["id"], "name": c.get("displayName") or c.get("name", ""), "service": c.get("service", ""), "queue": "paused" if c.get("isQueuePaused") else "active"} for c in channels], indent=2))
        return

    # Column widths
    id_w = max(len(c["id"]) for c in channels)
    name_w = max(len(c.get("displayName") or c.get("name", "")) for c in channels)
    svc_w = max(len(c.get("service", "")) for c in channels)

    header = f"{'ID':<{id_w}}  {'Name':<{name_w}}  {'Service':<{svc_w}}  Queue"
    print(header)
    print("-" * len(header))
    for ch in channels:
        name = ch.get("displayName") or ch.get("name", "")
        paused = "paused" if ch.get("isQueuePaused") else "active"
        print(f"{ch['id']:<{id_w}}  {name:<{name_w}}  {ch.get('service', ''):<{svc_w}}  {paused}")


def cmd_tags(args: argparse.Namespace) -> None:
    org_id = get_organization_id()
    tags = fetch_tags_from_posts(org_id)
    if not tags:
        print("[]" if args.json else "No tags found on recent posts.")
        return

    if args.json:
        print(json_mod.dumps(tags, indent=2))
        return

    id_w = max(len(t["id"]) for t in tags)
    name_w = max(len(t.get("name", "")) for t in tags)

    header = f"{'ID':<{id_w}}  {'Name':<{name_w}}  Color"
    print(header)
    print("-" * len(header))
    for t in tags:
        print(f"{t['id']:<{id_w}}  {t.get('name', ''):<{name_w}}  {t.get('color', '')}")


def cmd_slots(args: argparse.Namespace) -> None:
    org_id = get_organization_id()
    channels = fetch_channels(org_id)
    ch = resolve_channel(args.channel, channels)

    schedule = ch.get("postingSchedule", [])
    if not schedule or all(s.get("paused") for s in schedule):
        print(f"No posting schedule configured for {ch.get('displayName', ch['id'])}.")
        return

    posts = fetch_scheduled_posts(org_id, ch["id"])
    slots = compute_free_slots(schedule, posts, days=args.days, max_slots=args.count)
    if not slots:
        print("[]" if args.json else f"No free slots found in the next {args.days} days.")
        return

    if args.json:
        print(json_mod.dumps([s.isoformat() for s in slots], indent=2))
        return

    print(f"Next free slots for {ch.get('displayName', ch['id'])} ({ch.get('service', '')}):\n")
    for s in slots:
        print(f"  {s.strftime('%a %Y-%m-%d %H:%M')} UTC")


def cmd_posts(args: argparse.Namespace) -> None:
    org_id = get_organization_id()
    channels = fetch_channels(org_id)

    # Build filter
    filt: dict = {}
    if args.status:
        filt["status"] = [s.strip() for s in args.status.split(",")]
    if args.channel:
        ch = resolve_channel(args.channel, channels)
        filt["channelIds"] = [ch["id"]]
    if args.start or args.end:
        due_at: dict = {}
        if args.start:
            due_at["start"] = args.start
        if args.end:
            due_at["end"] = args.end
        filt["dueAt"] = due_at

    # Channel lookup for display
    ch_map = {c["id"]: c for c in channels}

    fetch_all = getattr(args, "all", False)
    limit = None if fetch_all else args.limit
    cursor = None
    shown = 0
    page = 1
    json_results: list[dict] = []

    while True:
        batch = 100 if fetch_all else min(limit - shown, 100)
        variables: dict = {
            "input": {"organizationId": org_id},
            "first": batch,
        }
        if filt:
            variables["input"]["filter"] = filt
        if args.sort:
            field, _, direction = args.sort.partition(":")
            variables["input"]["sort"] = [{"field": field, "direction": direction or "desc"}]
        if cursor:
            variables["after"] = cursor

        data = graphql_request(
            """
            query GetPosts($input: PostsInput!, $first: Int, $after: String) {
                posts(input: $input, first: $first, after: $after) {
                    edges {
                        node {
                            id
                            text
                            status
                            dueAt
                            sentAt
                            channelId
                            tags { name }
                            assets { id type mimeType source thumbnail }
                        }
                    }
                    pageInfo {
                        hasNextPage
                        endCursor
                    }
                }
            }
            """,
            variables,
        )

        posts_data = data.get("posts", {})
        edges = posts_data.get("edges", [])
        page_info = posts_data.get("pageInfo", {})

        if not edges and shown == 0:
            print("[]" if args.json else "No posts found.")
            return

        for edge in edges:
            node = edge["node"]
            if args.json:
                json_results.append(node)
                shown += 1
                continue

            ch_info = ch_map.get(node.get("channelId"), {})
            ch_label = f'{ch_info.get("displayName", "?")} ({ch_info.get("service", "?")})' if ch_info else node.get("channelId", "?")
            ts = node.get("dueAt") or node.get("sentAt") or ""
            if ts:
                # Strip sub-second precision and T separator: 2026-03-09T13:38:40.939Z → 2026-03-09 13:38Z
                ts = ts.split(".")[0].replace("T", " ").rstrip("Z") + "Z"
            status = node.get("status", "")
            tag_names = ", ".join(t["name"] for t in node.get("tags", []) if t.get("name"))
            text_preview = (node.get("text") or "")[:80].replace("\n", " ")
            if len(node.get("text") or "") > 80:
                text_preview += "..."

            print(f"  {node['id']}  [{status:<9}]  {ts:<25}  {ch_label}")
            if text_preview:
                print(f"    {text_preview}")
            if tag_names:
                print(f"    tags: {tag_names}")
            assets = node.get("assets") or []
            if assets:
                kinds = {}
                for a in assets:
                    mime = (a.get("mimeType") or "").split("/")[0] or "file"
                    kinds[mime] = kinds.get(mime, 0) + 1
                summary = ", ".join(f"{v} {k}{'s' if v > 1 else ''}" for k, v in kinds.items())
                print(f"    assets: {summary}")
            shown += 1

        has_next = page_info.get("hasNextPage", False)
        cursor = page_info.get("endCursor")

        if not has_next or (limit is not None and shown >= limit):
            break

        # Prompt for next page (auto-continue when piped or --json)
        if sys.stdout.isatty() and not args.json:
            try:
                answer = input(f"\n-- Page {page} ({shown} posts shown). Next page? [Y/n] ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if answer and answer != "y":
                break
        page += 1
        if sys.stdout.isatty():
            print()

    if args.json:
        print(json_mod.dumps(json_results, indent=2))
    else:
        print(f"\nTotal: {shown} post(s) shown.")


def cmd_delete(args: argparse.Namespace) -> None:
    data = graphql_request(
        """
        mutation DeletePost($input: DeletePostInput!) {
            deletePost(input: $input) {
                ... on DeletePostSuccess { id }
                ... on VoidMutationError { message }
            }
        }
        """,
        {"input": {"id": args.post_id}},
    )
    result = data.get("deletePost", {})
    if "id" in result:
        print(f"Deleted post {result['id']}")
    elif "message" in result:
        print(f"Error: {result['message']}", file=sys.stderr)
        sys.exit(1)
    else:
        print(f"Error: Unexpected response: {result}", file=sys.stderr)
        sys.exit(1)


def cmd_post(args: argparse.Namespace) -> None:
    # Read text
    if args.text:
        text = args.text.strip()
    else:
        text_path = Path(args.text_file)
        if not text_path.exists():
            print(f"Error: Text file not found: {args.text_file}", file=sys.stderr)
            sys.exit(1)
        text = text_path.read_text().strip()
    if not text:
        print("Error: Post text is empty.", file=sys.stderr)
        sys.exit(1)

    # Resolve media
    image_urls = []
    if args.image:
        for img in args.image:
            image_urls.append(upload_image(img))
    video_url = args.video if hasattr(args, "video") else None

    # Determine scheduling mode
    mode = "addToQueue"
    due_at = None
    if args.schedule:
        low = args.schedule.lower()
        if low == "next":
            mode = "shareNext"
        elif low == "now":
            mode = "shareNow"
        else:
            mode = "customScheduled"
            # Validate ISO datetime
            try:
                dt = datetime.fromisoformat(args.schedule)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                due_at = dt.isoformat()
            except ValueError:
                print(
                    f"Error: Invalid schedule value '{args.schedule}'.\n"
                    "Use 'next', 'now', or an ISO datetime (e.g. 2026-03-28T10:00:00Z).",
                    file=sys.stderr,
                )
                sys.exit(1)

    org_id = get_organization_id()
    channels = fetch_channels(org_id)

    # Resolve tags
    tag_ids = None
    if args.tags:
        known_tags = fetch_tags_from_posts(org_id)
        tag_ids = resolve_tag_ids(args.tags, known_tags)

    # Resolve target channels
    if args.channel.lower() == "all":
        targets = channels
    else:
        targets = [resolve_channel(args.channel, channels)]

    # Dry run — preview and exit
    if args.dry_run:
        for ch in targets:
            ch_name = ch.get("displayName") or ch.get("name", ch["id"])
            preview = {"channel": f"{ch_name} ({ch.get('service', '')})", "mode": mode, "text": text[:120] + ("..." if len(text) > 120 else "")}
            if due_at:
                preview["dueAt"] = due_at
            if tag_ids:
                preview["tagIds"] = tag_ids
            if image_urls:
                preview["images"] = image_urls
            if video_url:
                preview["video"] = video_url
            print(json_mod.dumps(preview, indent=2))
        return

    # Create posts
    failures = 0
    for ch in targets:
        ch_name = ch.get("displayName") or ch.get("name", ch["id"])
        result = create_post(
            channel_id=ch["id"],
            text=text,
            mode=mode,
            due_at=due_at,
            tag_ids=tag_ids,
            image_urls=image_urls or None,
            video_url=video_url,
        )

        if "post" in result:
            post = result["post"]
            sched_info = f" at {post['dueAt']}" if post.get("dueAt") else ""
            print(f"[OK] {ch_name}: Post {post['id']} created{sched_info}")
        elif "message" in result:
            print(f"[FAIL] {ch_name}: {result['message']}", file=sys.stderr)
            failures += 1
        else:
            print(f"[FAIL] {ch_name}: Unexpected response: {result}", file=sys.stderr)
            failures += 1

    if failures and len(targets) > 1:
        print(f"\n{failures}/{len(targets)} channel(s) failed.", file=sys.stderr)
        sys.exit(1)
    elif failures:
        sys.exit(1)


def _resolve_schedule(value: str) -> tuple[str, str | None]:
    """Map --schedule input to (mode, dueAt). Exits on invalid ISO datetimes."""
    low = value.lower()
    if low == "next":
        return "shareNext", None
    if low == "now":
        return "shareNow", None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        print(
            f"Error: Invalid schedule value '{value}'.\n"
            "Use 'next', 'now', or an ISO datetime (e.g. 2026-03-28T10:00:00Z).",
            file=sys.stderr,
        )
        sys.exit(1)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return "customScheduled", dt.isoformat()


def cmd_edit(args: argparse.Namespace) -> None:
    existing = fetch_post_by_id(args.post_id)
    if not existing:
        print(f"Error: post {args.post_id} not found.", file=sys.stderr)
        sys.exit(1)

    # Text
    if args.text:
        new_text = args.text.strip()
    elif args.text_file:
        text_path = Path(args.text_file)
        if not text_path.exists():
            print(f"Error: Text file not found: {args.text_file}", file=sys.stderr)
            sys.exit(1)
        new_text = text_path.read_text().strip()
    else:
        new_text = existing.get("text") or ""
    if not new_text:
        print("Error: Post text is empty.", file=sys.stderr)
        sys.exit(1)

    # Scheduling
    if args.schedule:
        mode, due_at = _resolve_schedule(args.schedule)
    else:
        due_at = existing.get("dueAt")
        mode = "customScheduled" if due_at else "addToQueue"

    # Tags
    if args.tags is not None:
        if args.tags.strip() == "":
            tag_ids: list[str] = []
        else:
            org_id = get_organization_id()
            known = fetch_tags_from_posts(org_id)
            tag_ids = resolve_tag_ids(args.tags, known)
    else:
        tag_ids = [t["id"] for t in (existing.get("tags") or []) if t.get("id")]

    # Images
    if args.no_images:
        image_urls: list[str] = []
    elif args.image:
        image_urls = [upload_image(i) for i in args.image]
    else:
        image_urls = [a["source"] for a in (existing.get("assets") or []) if a.get("source")]

    if args.dry_run:
        preview = {
            "post_id": args.post_id,
            "mode": mode,
            "dueAt": due_at,
            "text": new_text[:120] + ("..." if len(new_text) > 120 else ""),
            "tagIds": tag_ids,
            "images": image_urls,
        }
        print(json_mod.dumps(preview, indent=2))
        return

    result = update_post(
        args.post_id,
        text=new_text,
        mode=mode,
        due_at=due_at,
        tag_ids=tag_ids,
        image_urls=image_urls,
    )
    if "post" in result:
        post = result["post"]
        sched = f" at {post['dueAt']}" if post.get("dueAt") else ""
        print(f"[OK] Post {post['id']} updated{sched}")
    elif "message" in result:
        print(f"[FAIL] {result['message']}", file=sys.stderr)
        sys.exit(1)
    else:
        print(f"[FAIL] Unexpected response: {result}", file=sys.stderr)
        sys.exit(1)


# ---------------------------------------------------------------------------
# download
# ---------------------------------------------------------------------------


MIME_EXT_OVERRIDES = {"jpeg": "jpg"}


def _ext_from_mime(mime: str) -> str:
    if not mime or "/" not in mime:
        return "bin"
    sub = mime.split("/", 1)[1].lower()
    return MIME_EXT_OVERRIDES.get(sub, sub)


def _validate_filename_pattern(pattern: str) -> None:
    if "hh" in pattern:
        print(
            "Error: --filename-pattern uses lowercase 'hh'. "
            "Use uppercase 'HH' for hour and 'MM' for minute "
            "(lowercase 'mm' means month).",
            file=sys.stderr,
        )
        sys.exit(1)


def _apply_filename_pattern(pattern: str, post: dict) -> str:
    ts = post.get("dueAt") or post.get("sentAt")
    if not ts:
        raise ValueError(f"post {post.get('id')} has no dueAt/sentAt for pattern substitution")
    dt = datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(timezone.utc)
    # Longest tokens first so 'yyyy' isn't shadowed by 'y', etc.
    out = pattern
    out = out.replace("yyyy", dt.strftime("%Y"))
    out = out.replace("HH", dt.strftime("%H"))
    out = out.replace("MM", dt.strftime("%M"))
    out = out.replace("mm", dt.strftime("%m"))
    out = out.replace("dd", dt.strftime("%d"))
    out = out.replace("{id}", post.get("id", ""))
    return out


def _render_post_markdown(post: dict) -> str:
    tag_names = [t.get("name", "") for t in (post.get("tags") or []) if t.get("name")]
    tags_yaml = "[" + ", ".join(tag_names) + "]"
    fm = (
        "---\n"
        f"id: {post.get('id', '')}\n"
        f"dueAt: {post.get('dueAt', '') or ''}\n"
        f"sentAt: {post.get('sentAt', '') or ''}\n"
        f"status: {post.get('status', '')}\n"
        f"channelId: {post.get('channelId', '')}\n"
        f"tags: {tags_yaml}\n"
        "---\n\n"
    )
    return fm + (post.get("text") or "")


def cmd_download(args: argparse.Namespace) -> None:
    _validate_filename_pattern(args.filename_pattern)

    org_id = get_organization_id()
    channels = fetch_channels(org_id)
    ch_id = resolve_channel(args.channel, channels)["id"] if args.channel else None
    status = [s.strip() for s in args.status.split(",")] if args.status else None

    posts = fetch_posts_filtered(
        org_id,
        status=status,
        channel_id=ch_id,
        start=args.start,
        end=args.end,
        sort=args.sort,
        limit=None if args.all else args.limit,
        fetch_all=args.all,
    )
    if not posts:
        print("[]" if args.json else "No posts found.")
        return

    out_dir = Path(args.output_folder)
    plan_rows: list[dict] = []
    for p in posts:
        stem = _apply_filename_pattern(args.filename_pattern, p)
        md_path = out_dir / f"{stem}.md"
        image_jobs: list[tuple[str, Path]] = []
        if args.include_images:
            assets = [a for a in (p.get("assets") or []) if a.get("source")]
            for idx, a in enumerate(assets):
                ext = _ext_from_mime(a.get("mimeType") or "")
                suffix = "" if idx == 0 else f"_{idx + 1}"
                image_jobs.append((a["source"], out_dir / f"{stem}{suffix}.{ext}"))
        plan_rows.append({
            "post": p,
            "md_path": md_path,
            "image_jobs": image_jobs,
        })

    n_total = len(plan_rows)
    n_img_total = sum(len(r["image_jobs"]) for r in plan_rows)

    # Pre-compute skip flags so dry-run and execute agree
    for r in plan_rows:
        r["md_exists"] = r["md_path"].exists()
        r["image_exists"] = [ipath.exists() for _, ipath in r["image_jobs"]]

    if args.json:
        json_out = [{
            "post_id": r["post"]["id"],
            "dueAt": r["post"].get("dueAt"),
            "md_path": str(r["md_path"]),
            "md_exists": r["md_exists"],
            "images": [
                {"path": str(p), "exists": ex}
                for (_, p), ex in zip(r["image_jobs"], r["image_exists"])
            ],
        } for r in plan_rows]
        print(json_mod.dumps(json_out, indent=2))
    elif args.dry_run:
        print(f"DRY RUN — would write to {out_dir}/ (force={args.force})")
        for r in plan_rows:
            md_tag = "[overwrite]" if r["md_exists"] and args.force else ("[skip]" if r["md_exists"] else "[new]")
            print(f"  {md_tag} {r['md_path']}")
            for (_, ipath), ex in zip(r["image_jobs"], r["image_exists"]):
                itag = "[overwrite]" if ex and args.force else ("[skip]" if ex else "[new]")
                print(f"    {itag} image: {ipath}")
        if args.force:
            print(f"\n{n_total} markdown file(s), {n_img_total} image(s) — all will be (re)written.")
        else:
            md_skip = sum(1 for r in plan_rows if r["md_exists"])
            img_skip = sum(sum(r["image_exists"]) for r in plan_rows)
            print(
                f"\n{n_total} markdown file(s) ({md_skip} existing → skip), "
                f"{n_img_total} image(s) ({img_skip} existing → skip)."
            )
        return

    out_dir.mkdir(parents=True, exist_ok=True)
    if not args.json:
        print(f"Downloading {n_total} post(s) ({n_img_total} image(s)) to {out_dir}/ (force={args.force})", flush=True)
    md_n = md_skip = img_n = img_skip = img_fail = 0
    width = len(str(n_total))
    for i, r in enumerate(plan_rows, 1):
        md_path: Path = r["md_path"]
        if r["md_exists"] and not args.force:
            md_skip += 1
            md_status = "md skipped"
        else:
            md_path.write_text(_render_post_markdown(r["post"]))
            md_n += 1
            md_status = "md written"
        img_count = len(r["image_jobs"])
        img_done = img_skipped_this = 0
        img_bytes = 0
        for (url, ipath), ex in zip(r["image_jobs"], r["image_exists"]):
            if ex and not args.force:
                img_skip += 1
                img_skipped_this += 1
                continue
            try:
                resp = requests.get(url, timeout=30)
                resp.raise_for_status()
                ipath.write_bytes(resp.content)
                img_n += 1
                img_done += 1
                img_bytes += len(resp.content)
            except requests.RequestException as e:
                print(f"  [{i:>{width}}/{n_total}] image FAIL {ipath.name}: {e}", file=sys.stderr, flush=True)
                img_fail += 1
        if not args.json:
            parts = [md_status]
            if img_count:
                if img_done:
                    parts.append(f"+{img_done} image ({img_bytes/1024:.0f} KB)")
                if img_skipped_this:
                    parts.append(f"{img_skipped_this} image skipped")
            print(f"  [{i:>{width}}/{n_total}] {md_path.name}  ({', '.join(parts)})", flush=True)

    summary = f"Done. Wrote {md_n} md, {img_n} image(s); skipped {md_skip} md, {img_skip} image(s)"
    if img_fail:
        summary += f"; {img_fail} image download(s) failed"
    if not args.json:
        print(summary)


# ---------------------------------------------------------------------------
# CLI parser
# ---------------------------------------------------------------------------


def _date_type(value: str) -> str:
    """Argparse type: parse a date/datetime string into ISO format for the API."""
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid date '{value}', use ISO format: 2026-03-01 or 2026-03-01T09:00:00Z")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def _limit_type(value: str) -> int:
    n = int(value)
    if n < 1 or n > 100:
        raise argparse.ArgumentTypeError("must be between 1 and 100")
    return n


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="buffer_post",
        description="Create and schedule social media posts via the Buffer GraphQL API.",
        epilog="Examples:\n"
               "  buffer_post channels\n"
               "  buffer_post posts --status scheduled --limit 10\n"
               "  buffer_post post --channel all --text 'Hello!' --schedule next\n"
               "  buffer_post --json slots --channel MyChannel\n"
               "\n"
               "Channel selection:\n"
               "  Channels can be matched by ID, name, or display name.\n"
               "  When multiple channels share a name, use name:service to disambiguate:\n"
               "    --channel TheName:linkedin\n"
               "    --channel 'Some Name:linkedin'   (quote names with spaces)\n"
               "\n"
               "Authentication:\n"
               "  Set BUFFER_API_KEY in .env, export it as an env var, or pass --api-key.\n"
               "  Get your token at https://publish.buffer.com/settings/api",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--json", action="store_true", help="Output results as JSON")
    parser.add_argument("--api-key", metavar="TOKEN", help="Buffer API token (overrides .env and BUFFER_API_KEY env var)")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser(
        "channels",
        help="List all available channels",
        description="List all social media channels connected to your Buffer account.\n\n"
                    "Example:\n"
                    "  buffer_post channels\n"
                    "  buffer_post --json channels",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    sub.add_parser(
        "tags",
        help="List all known tags",
        description="List tags found on recent posts (scheduled and sent).\n"
                    "Tags are extracted from existing posts since the Buffer API\n"
                    "has no direct tags endpoint.\n\n"
                    "Example:\n"
                    "  buffer_post tags\n"
                    "  buffer_post --json tags",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    posts_p = sub.add_parser(
        "posts",
        help="List posts with pagination",
        description="List posts with optional filters for status, channel, date range,\n"
                    "and sorting. Results are paginated interactively; when piped or\n"
                    "with --json, all results are printed without prompts.\n\n"
                    "Examples:\n"
                    "  buffer_post posts --status scheduled\n"
                    "  buffer_post posts --status sent --channel MyChannel --limit 10\n"
                    "  buffer_post posts --start 2026-03-01 --end 2026-04-01\n"
                    "  buffer_post --json posts --status sent --sort dueAt:asc",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    posts_p.add_argument("--status", help="Filter by status: scheduled, sent, draft, error (comma-separated)")
    posts_p.add_argument("--channel", help="Filter by channel ID, name, or name:service")
    posts_p.add_argument("--limit", type=_limit_type, default=20, metavar="N", help="Max posts to show, 1-100 (default: 20)")
    posts_p.add_argument("--all", action="store_true", help="Fetch all posts (overrides --limit, paginates through everything)")
    posts_p.add_argument("--start", type=_date_type, metavar="DATE", help="Start date (ISO: 2026-03-01 or 2026-03-01T09:00:00Z)")
    posts_p.add_argument("--end", type=_date_type, metavar="DATE", help="End date (ISO: 2026-04-01 or 2026-04-01T00:00:00Z)")
    posts_p.add_argument("--sort", help="Sort field:direction, e.g. dueAt:asc, createdAt:desc (default: dueAt:desc)")

    slots_p = sub.add_parser(
        "slots",
        help="Show upcoming free scheduling slots",
        description="Show the next available posting slots for a channel based on its\n"
                    "configured posting schedule, excluding times that already have a\n"
                    "scheduled post. Times are displayed in UTC.\n\n"
                    "Examples:\n"
                    "  buffer_post slots --channel MyChannel\n"
                    "  buffer_post slots --channel MyChannel --days 30 --count 50\n"
                    "  buffer_post --json slots --channel TheName:linkedin",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    slots_p.add_argument("--channel", required=True, help="Channel ID, name, or name:service")
    slots_p.add_argument("--days", type=int, default=14, help="Days to look ahead (default: 14)")
    slots_p.add_argument("--count", type=int, default=20, help="Max slots to show (default: 20)")

    del_p = sub.add_parser(
        "delete",
        help="Delete a post by ID",
        description="Permanently delete a post from Buffer.\n"
                    "Use 'posts' to find post IDs.\n\n"
                    "Example:\n"
                    "  buffer_post delete 6994d4d0117e1583730cfa7b",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    del_p.add_argument("post_id", help="Post ID to delete (find IDs via 'posts' command)")

    edit_p = sub.add_parser(
        "edit",
        help="Edit an existing post by ID",
        description="Update text, schedule, tags, or images of an existing post.\n"
                    "Flags that are omitted leave the existing value untouched.\n\n"
                    "Examples:\n"
                    "  buffer_post edit 6994d4d0117e1583730cfa7b --text 'Updated copy'\n"
                    "  buffer_post edit <id> --text-file new.txt --schedule 2026-04-01T14:00:00Z\n"
                    "  buffer_post edit <id> --tags marketing,launch\n"
                    "  buffer_post edit <id> --tags ''                # clear tags\n"
                    "  buffer_post edit <id> --image new.jpg --image other.jpg\n"
                    "  buffer_post edit <id> --no-images              # clear all images\n"
                    "  buffer_post edit <id> --text 'preview only' --dry-run",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    edit_p.add_argument("post_id", help="Post ID to edit (find IDs via 'posts' command)")
    edit_text_group = edit_p.add_mutually_exclusive_group()
    edit_text_group.add_argument("--text", help="New inline text (omit to keep existing)")
    edit_text_group.add_argument("--text-file", help="Path to file with new text (omit to keep existing)")
    edit_p.add_argument("--schedule", help="'next', 'now', or ISO datetime; omit to keep current schedule")
    edit_p.add_argument("--tags", help="Comma-separated tag names/IDs (replace all); pass empty string '' to clear; omit to keep existing")
    edit_img_group = edit_p.add_mutually_exclusive_group()
    edit_img_group.add_argument("--image", action="append", help="Replace images; repeat for multiple (omit to keep existing)")
    edit_img_group.add_argument("--no-images", action="store_true", help="Remove all images from the post")
    edit_p.add_argument("--dry-run", action="store_true", help="Preview the edit payload without sending")

    post_p = sub.add_parser(
        "post",
        help="Create or schedule a post",
        description="Create a new post on one or all channels. Provide text inline\n"
                    "with --text or from a file with --text-file. By default the post\n"
                    "is added to the queue. Use --schedule to control timing.\n\n"
                    "Channels can be specified by ID, display name, or name:service\n"
                    "for disambiguation. Quote names with spaces:\n"
                    "  --channel TheName:linkedin\n"
                    "  --channel 'Some Name:linkedin'\n\n"
                    "Examples:\n"
                    "  buffer_post post --channel MyChannel --text 'Hello world!'\n"
                    "  buffer_post post --channel 'Some Name:linkedin' --text-file post.txt --schedule next\n"
                    "  buffer_post post --channel all --text-file post.txt --schedule 2026-04-01T14:00:00Z\n"
                    "  buffer_post post --channel MyChannel --text-file post.txt --image photo.jpg --tags marketing,launch\n"
                    "  buffer_post post --channel all --text 'Launch!' --dry-run",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    post_p.add_argument("--channel", required=True, help="Channel ID, name, name:service, or 'all' for every channel")
    text_group = post_p.add_mutually_exclusive_group(required=True)
    text_group.add_argument("--text-file", help="Path to .txt file containing the post body")
    text_group.add_argument("--text", help="Inline post text (use quotes for multi-word)")
    post_p.add_argument("--image", action="append", help="Image path or URL; repeat for carousels (e.g. --image a.jpg --image b.jpg)")
    post_p.add_argument("--video", help="Public video URL to attach")
    post_p.add_argument("--schedule", help="When to publish: 'next' (next slot), 'now' (immediately), or ISO datetime; omit to add to queue")
    post_p.add_argument("--tags", help="Comma-separated tag names or IDs (e.g. marketing,launch)")
    post_p.add_argument("--dry-run", action="store_true", help="Preview the post payload without creating it")

    dl_p = sub.add_parser(
        "download",
        help="Download posts as markdown files (and optionally images)",
        description="Download matched posts to a local folder. Each post becomes a\n"
                    "markdown file with YAML frontmatter. The filename is derived from\n"
                    "--filename-pattern. With --include-images, attached images are\n"
                    "downloaded alongside, extension taken from the API's mimeType\n"
                    "(image/jpeg → .jpg, image/png → .png, etc.).\n\n"
                    "Filename pattern tokens (case-sensitive, applied longest-first):\n"
                    "  yyyy  4-digit UTC year of dueAt\n"
                    "  mm    2-digit UTC month\n"
                    "  dd    2-digit UTC day\n"
                    "  HH    2-digit UTC hour (uppercase)\n"
                    "  MM    2-digit UTC minute (uppercase — lowercase 'mm' means month)\n"
                    "  {id}  Buffer post ID\n\n"
                    "Examples:\n"
                    "  buffer_post download --status scheduled --channel MyChannel --all --include-images --dry-run\n"
                    "  buffer_post download --status scheduled --channel MyChannel --all --include-images\n"
                    "  buffer_post download --status sent --filename-pattern yyyy-mm-dd_HH-MM",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    dl_p.add_argument("--status", help="Filter by status: scheduled, sent, draft, error (comma-separated)")
    dl_p.add_argument("--channel", help="Filter by channel ID, name, or name:service")
    dl_p.add_argument("--limit", type=_limit_type, default=20, metavar="N", help="Max posts to download, 1-100 (default: 20)")
    dl_p.add_argument("--all", action="store_true", help="Fetch all matching posts (overrides --limit)")
    dl_p.add_argument("--start", type=_date_type, metavar="DATE", help="Start date (ISO: 2026-03-01 or 2026-03-01T09:00:00Z)")
    dl_p.add_argument("--end", type=_date_type, metavar="DATE", help="End date (ISO: 2026-04-01 or 2026-04-01T00:00:00Z)")
    dl_p.add_argument("--sort", help="Sort field:direction, e.g. dueAt:asc (default server-side)")
    dl_p.add_argument("--output-folder", default="posts/old", help="Destination directory (default: posts/old)")
    dl_p.add_argument(
        "--filename-pattern",
        default="yyyymmdd_HHMM",
        help="Case-sensitive tokens: yyyy mm(=month) dd HH(=hour) MM(=minute) {id} (default: yyyymmdd_HHMM)",
    )
    dl_p.add_argument("--include-images", action="store_true", help="Also download attached images")
    dl_p.add_argument("--force", action="store_true", help="Overwrite existing files (default: skip files that already exist)")
    dl_p.add_argument("--dry-run", action="store_true", help="Show planned writes without touching disk")

    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    # Allow --api-key to override .env / env var
    if args.api_key:
        global API_KEY
        API_KEY = args.api_key

    dispatch = {
        "channels": cmd_channels,
        "tags": cmd_tags,
        "posts": cmd_posts,
        "slots": cmd_slots,
        "delete": cmd_delete,
        "post": cmd_post,
        "edit": cmd_edit,
        "download": cmd_download,
    }
    dispatch[args.command](args)


if __name__ == "__main__":
    main()
