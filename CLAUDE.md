# Buffer CLI — Project Guide

Single-file Python CLI (`buffer_post.py`) for creating, editing, scheduling and archiving
social media posts via the **Buffer GraphQL API**. No browser needed.

## Docs — load on demand

Detail lives under `docs/`, reached by plain links so it stays out of context until read.

| Read | When |
|------|------|
| [docs/buffer-api-core.md](docs/buffer-api-core.md) | Touching `graphql_request()`, auth, retries, rate limits, pagination, or the error model. Also has the official-docs links + changelog. |
| [docs/buffer-api-posts.md](docs/buffer-api-posts.md) | Writing or changing **any** GraphQL query or mutation payload — field lists, enums, asset/metadata/filter shapes, deprecations. |
| [docs/testing.md](docs/testing.md) | Verifying a change. Smoke suite, the creates-nothing payload probe, schema-drift introspection. |
| [docs/backlog.md](docs/backlog.md) | Planning a new feature — the unused API surface, ranked. |

The Buffer schema moves weekly. Before changing a mutation, check the changelog
(linked in `buffer-api-core.md`) or introspect — don't guess from memory.

### Keep this split — maintenance rule

This file is always in context; `docs/` is not. Protect that. New knowledge goes in a
`docs/` chunk **by default** — append to whichever trigger already covers it.

A line earns a place in CLAUDE.md only if it is needed on *almost every* task, or is a
trap-warning preventing a concrete bug (one sentence; detail in `docs/`). The Invariants
section is the model: state the rule, not the reasoning.

**Soft budget ~100 lines.** Over it, or a section past a screen → extract a new `docs/`
chunk and add a table row with a *when-to-read trigger*; a bare title won't make lazy
loading work. Split chunks by task ("what does one job load together?"), not by taxonomy.
Each fact lives in exactly one file. Never convert these links to `@` imports.

## Setup

```bash
python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
```

`.env` requires `BUFFER_API_KEY` (from https://publish.buffer.com/settings/api).
Optional `BUFFER_ORG_ID` pins an organization; otherwise the first org with channels wins.

Python 3.12+, `argparse` subcommands, deps in `requirements.txt` (requests, python-dotenv).

## CLI commands

| Command | Purpose |
|---------|---------|
| `channels` | List connected social channels |
| `tags` | List tags found on recent posts |
| `posts` | List posts with filters (status, channel, date range/`--year`, sort) and pagination |
| `slots` | Show free scheduling slots for a channel |
| `post` | Create/schedule a post (one channel, a comma-separated list, or `all`) |
| `edit` | Update text, schedule, tags, or images of an existing post |
| `delete` | Delete a post by ID |
| `download` | Archive posts as markdown (+images), flat or in per-channel folders, batched |

Global flags: `--json` (machine-readable output), `--api-key TOKEN` (override .env).

## Invariants — don't break these

Each of these is load-bearing; the detail behind them is in `docs/`.

- **Assets go through `build_assets()`.** It is the only place that emits the
  `[AssetInput!]!` shape (`[{image:{url}}, {video:{url}}]`). The old wrapper `AssetsInput`
  (`{images:[], videos:[]}`) was deleted from the schema 2026-05-12 and now fails variable
  coercion. Never hand-roll an asset payload.
- **Every mutation spreads `... on MutationError { message }`** as a catch-all, so a new
  error member doesn't break the client. `RestProxyError { code }` is spread separately —
  `code` exists only there.
- **Date filters use `DateTimeComparator`** (`dueAt: {start, end}`), never the deprecated
  `startDate` / `endDate`.
- **Asset URLs must be public, direct, HTTPS and stable until publish time.** There is no
  upload endpoint. Local files get pushed to `0x0.st` first.
- **Reading assets back uses `source`, not `url`.**

## Design decisions

- **Channel disambiguation**: `name:service` syntax (e.g. `"OpenResearch:linkedin"`) —
  multiple channels can share a display name. `resolve_channels()` takes a comma-separated
  list; `channel_slug()` turns a channel into a `name-service` folder name, and the service
  suffix is load-bearing for the same reason.
- **Date filters are inclusive on both ends** and match `dueAt` only. `--year` goes through
  `resolve_date_range()`, shared by `posts` and `download` — don't reimplement the bounds.
- **Skip-existing is the resume mechanism**: `download` skips files already on disk unless
  `--force`, so an interrupted or rate-limited run resumes by re-running the same command.
  Don't "optimise" that into an overwrite.
- **Org ID caching**: `_cached_org_id` global avoids redundant API calls per session.
- **TTY-aware pagination**: `posts` prompts for the next page interactively, auto-continues
  when piped or `--json`.
- **`--text` vs `--text-file`**: mutually exclusive; one required for `post`, both optional
  for `edit` (omit to keep existing).
- **`--dry-run`**: prints the payload that *would* be sent. Keep it in sync with the real
  builder — a preview that lies is worse than none.
- **Multiple images**: `--image` is `action="append"` for carousels. `edit --no-images` clears.
- **Error handling**: distinct messages for 401/403, 429, GraphQL errors, MutationError.
  Posting to `all` channels continues past a per-channel failure.

## File layout

`buffer_post.py` is the CLI. `watermark.py` is a standalone companion that composites a
PNG onto downloaded images, filtering on the `yyyymmdd_HHMM` timestamp `download` writes
into filenames — it needs Pillow and talks to no API. `docs/` holds the on-demand chunks
above, `README.md` the user-facing examples, `.env` the API key (not committed).
