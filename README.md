# Buffer CLI

Create and schedule social media posts via the Buffer API from the command line.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Create a `.env` file with your Buffer API token (get one at https://publish.buffer.com/settings/api):

```
BUFFER_API_KEY=your_token_here
```

## Commands

### List channels

```bash
python buffer_post.py channels
```

Shows all connected social channels with their IDs, names, and service types.

### List tags

```bash
python buffer_post.py tags
```

Shows all tags found on recent posts (scheduled and sent).

### List posts

```bash
python buffer_post.py posts
```

Filter by status, channel, and date range:

```bash
python buffer_post.py posts --status scheduled
python buffer_post.py posts --status sent --channel "My Twitter" --limit 10
python buffer_post.py posts --status sent --start 2026-03-01 --end 2026-04-01
python buffer_post.py posts --status draft,scheduled --sort dueAt:asc
```

Options:
- `--status` — Filter by status: `scheduled`, `sent`, `draft`, `error` (comma-separated)
- `--channel` — Filter by channel ID or name
- `--start` — Start date filter (ISO format: `2026-03-01` or `2026-03-01T09:00:00Z`)
- `--end` — End date filter (ISO format: `2026-04-01` or `2026-04-01T00:00:00Z`)
- `--limit` — Max posts to show, 1-100 (default: 20)
- `--sort` — Sort field and direction, e.g. `dueAt:asc`, `createdAt:desc`

Results are paginated interactively. When piped, all results are printed without prompts.

### Show free scheduling slots

```bash
python buffer_post.py slots --channel "My Twitter"
python buffer_post.py slots --channel "My Twitter" --days 30 --count 50
```

Options:
- `--channel` — Channel ID or name (required)
- `--days` — Days to look ahead (default: 14)
- `--count` — Max slots to show (default: 20)

### Create a post

Add to queue (default):

```bash
python buffer_post.py post --channel "My Twitter" --text "Hello world!"
python buffer_post.py post --channel "My Twitter" --text-file post.txt
```

Use `--text` for inline text or `--text-file` for a file (mutually exclusive, one required).

Schedule for next available slot:

```bash
python buffer_post.py post --channel "My Twitter" --text-file post.txt --schedule next
```

Publish immediately:

```bash
python buffer_post.py post --channel "My Twitter" --text-file post.txt --schedule now
```

Schedule at a specific time:

```bash
python buffer_post.py post --channel "My Twitter" --text-file post.txt --schedule 2026-04-01T14:00:00Z
```

With images (repeatable for carousels):

```bash
python buffer_post.py post --channel "My Twitter" --text-file post.txt --image photo.jpg
python buffer_post.py post --channel "My Twitter" --text-file post.txt --image img1.jpg --image img2.jpg
```

With a video:

```bash
python buffer_post.py post --channel "My Twitter" --text-file post.txt --video https://example.com/video.mp4
```

With tags:

```bash
python buffer_post.py post --channel "My Twitter" --text-file post.txt --tags "marketing,launch"
```

Post to all channels:

```bash
python buffer_post.py post --channel all --text-file post.txt --schedule next
```

Preview without creating (dry run):

```bash
python buffer_post.py post --channel all --text "Launch day!" --tags product --dry-run
```

### Delete a post

```bash
python buffer_post.py delete <post-id>
```

### JSON output

Add `--json` before the subcommand for machine-readable output:

```bash
python buffer_post.py --json channels
python buffer_post.py --json posts --status scheduled --limit 50
python buffer_post.py --json tags
python buffer_post.py --json slots --channel "My Twitter"
```

## Notes

- **Channel disambiguation**: When multiple channels share a name, use `name:service` syntax (e.g. `"OpenResearch:linkedin"`).
- Channel names are matched case-insensitively by ID, name, or display name.
- Tags are resolved by name against tags found on recent posts. Unknown names are passed as raw IDs.
- Local image files are uploaded to a temporary hosting service (0x0.st). You can also pass a public URL directly.
- Times in `slots` output and `--schedule` are in UTC.
