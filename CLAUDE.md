# Buffer CLI — Project Guide

## Overview

Single-file Python CLI (`buffer_post.py`) for creating and scheduling social media posts via the **Buffer GraphQL API**. No browser needed.

## Tech Stack

- Python 3.12+, single script (`buffer_post.py`)
- Dependencies: see `requirements.txt`
- CLI: `argparse` with subcommands
- Env: `python3 -m venv .venv`, secrets in `.env`

## Setup

```bash
python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
```

`.env` requires `BUFFER_API_KEY` (get from https://publish.buffer.com/settings/api).
Optional: `BUFFER_ORG_ID` to pin a specific organization.

## Buffer API — Key Constraints

These were discovered during development and are important context:

- **GraphQL only** — endpoint: `https://api.buffer.com`, POST with Bearer token
- **No direct tags query** — tags are extracted from recent posts (scheduled + sent, 100 each). The `Tag` type has `id`, `name`, `color`, `isLocked`.
- **No image upload endpoint** — the API only accepts image URLs in `assets.images[].url`. Local files are uploaded to `0x0.st` as a workaround.
- **Organization ID required** for channels, posts, tags queries. Auto-detected: picks first org with channels, or use `BUFFER_ORG_ID`.
- **Pagination max: 100 items** per request (enforced server-side for third-party clients).
- **Rate limit: 100 requests / 15 minutes**. HTTP 429 with `retryAfter` header. The script retries up to 3 times.
- **`createPost` mutation** — requires `channelId`, `schedulingType` (always `automatic`), `mode` (ShareMode enum: `addToQueue`, `shareNow`, `shareNext`, `customScheduled`), and optionally `dueAt`, `tagIds`, `assets`.
- **`deletePost` mutation** — returns `DeletePostSuccess { id }` or `VoidMutationError { message }`.
- **Asset type fields**: `id`, `type`, `mimeType`, `source` (the URL), `thumbnail`. Note: the field is `source`, NOT `url`.
- **Channel `postingSchedule`**: array of `{ day, times: ["HH:MM"], paused }`. Used by `slots` command to compute free slots.

## CLI Commands

| Command | Purpose |
|---------|---------|
| `channels` | List connected social channels |
| `tags` | List tags found on recent posts |
| `posts` | List posts with filters (status, channel, date range, sort) and pagination |
| `slots` | Show free scheduling slots for a channel |
| `post` | Create/schedule a post (to one or all channels) |
| `delete` | Delete a post by ID |

Global flags: `--json` (machine-readable output), `--api-key TOKEN` (override .env).

## Key Design Decisions

- **Channel disambiguation**: `name:service` syntax (e.g. `"OpenResearch:linkedin"`) because multiple channels can share a display name.
- **Org ID caching**: `_cached_org_id` global avoids redundant API calls within a session.
- **TTY-aware pagination**: `posts` command prompts interactively for next page, auto-continues when piped or `--json`.
- **`--text` vs `--text-file`**: mutually exclusive group, one required. Inline text for quick posts.
- **`--dry-run`**: previews the mutation payload as JSON without creating the post.
- **Multiple images**: `--image` is `action="append"` for carousel support.
- **Error handling**: distinct messages for 401/403, 429, GraphQL errors, MutationError. When posting to `all` channels, failures don't stop other channels.

## File Layout

```
buffer_post.py     — the CLI tool (all logic in one file)
requirements.txt   — requests, python-dotenv
.env               — BUFFER_API_KEY (not committed)
.gitignore         — .venv/, .env, __pycache__/, .claude/
README.md          — user-facing docs with examples
CLAUDE.md          — this file
```

## Testing

All commands are tested against the live Buffer API. There are no unit tests — verify changes by running commands:

```bash
python buffer_post.py channels
python buffer_post.py tags
python buffer_post.py posts --status scheduled --limit 3
python buffer_post.py slots --channel "OpenResearch:linkedin"
python buffer_post.py post --channel "OpenResearch:linkedin" --text "test" --dry-run
python buffer_post.py --json channels
```
