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

### Naming a channel

Every `--channel` flag accepts an ID, a name, a display name, or `name:service`. Matching
is case-insensitive.

**Names with spaces must be quoted** — the whole argument, including the `:service` part:

```bash
python buffer_post.py posts --channel "Manuel Bogner:linkedin"
python buffer_post.py post --channel "Manuel Bogner:linkedin" --text "Hello"
python buffer_post.py download --channel "Manuel Bogner:linkedin" --all --per-channel
```

Without quotes the shell splits on the space and the command fails:

```bash
python buffer_post.py posts --channel Manuel Bogner:linkedin     # ✗ wrong
python buffer_post.py posts --channel "Manuel Bogner:linkedin"   # ✓ right
python buffer_post.py posts --channel Manuel\ Bogner:linkedin    # ✓ also fine
```

The `:service` suffix disambiguates channels that share a name — `OpenResearch` is both a
LinkedIn page and a Facebook page here, so a bare `--channel OpenResearch` is ambiguous.
Drop the suffix only when the name is unique.

**Several channels** go in one quoted, comma-separated string. Spaces after the commas are
ignored:

```bash
python buffer_post.py download --channel "Manuel Bogner:linkedin,OpenResearch:facebook" --all
python buffer_post.py download --channel "Manuel Bogner:linkedin, OpenResearch:facebook" --all
python buffer_post.py post --channel "Manuel Bogner:linkedin,openresearch_com:instagram" --text "Hi"
```

**Forms can be mixed** inside one list — each entry is resolved independently, so an ID
sits happily next to a `name:service`. That is the way out if a channel name contains a
comma (which would otherwise be read as a separator): run `channels` to get its ID and use
that entry alone in ID form.

```bash
python buffer_post.py post --channel "697b634c31b76c40ca0cc92b,OpenResearch:facebook" --text "Hi"
python buffer_post.py download --channel 697b634c31b76c40ca0cc92b --all
```

**Duplicates are collapsed.** Naming the same channel twice — even by two different forms —
targets it once, so you never double-post:

```bash
# both entries are the same Facebook page → one post, not two
python buffer_post.py post --channel "OpenResearch:facebook,674dc60b57675dc8286bfdd6" --text "Hi"
```

**An unknown entry aborts the whole command** before anything is sent, and lists what is
available:

```
Error: Channel 'NoSuchChannel' not found.
Available: OpenResearch:facebook, openresearch_com:instagram, Manuel Bogner:linkedin, OpenResearch:linkedin
```

So a typo in a five-channel list costs you nothing — no partial posting.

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
python buffer_post.py posts --status sent --year 2025
python buffer_post.py posts --year                       # current year
python buffer_post.py posts --status draft,scheduled --sort dueAt:asc
```

Options:
- `--status` — Filter by status: `scheduled`, `sent`, `draft`, `error` (comma-separated)
- `--channel` — Filter by channel ID or name
- `--start` — Start date filter (ISO format: `2026-03-01` or `2026-03-01T09:00:00Z`)
- `--end` — End date filter (ISO format: `2026-04-01` or `2026-04-01T00:00:00Z`)
- `--year` — Whole calendar year, e.g. `--year 2026`; bare `--year` means the current
  year. Cannot be combined with `--start`/`--end`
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

Post to several named channels — comma-separated, each accepting the same forms as a
single `--channel` (ID, name, or `name:service`):

```bash
python buffer_post.py post --channel "OpenResearch:linkedin,OpenResearch:facebook" --text-file post.txt
python buffer_post.py post --channel "My Twitter,My LinkedIn" --text-file post.txt --schedule next
```

Post to every connected channel:

```bash
python buffer_post.py post --channel all --text-file post.txt --schedule next
```

One post is created per channel, each independent. A *typo* in the channel list aborts
before anything is sent (see [Naming a channel](#naming-a-channel)); a channel that fails
at *creation* time — rejected text, hit posting limit — does not stop the others, and the
exit code is non-zero if any failed.

Preview without creating (dry run):

```bash
python buffer_post.py post --channel all --text "Launch day!" --tags product --dry-run
```

### Edit a post

Update the text, schedule, tags, or images of an existing post. Omit a flag to keep the
current value.

```bash
python buffer_post.py edit <post-id> --text "revised copy"
python buffer_post.py edit <post-id> --text-file revised.txt
python buffer_post.py edit <post-id> --schedule 2026-05-01T09:00:00Z
python buffer_post.py edit <post-id> --tags "marketing,launch"   # replaces all tags
python buffer_post.py edit <post-id> --tags ""                   # clears tags
python buffer_post.py edit <post-id> --image new.jpg             # replaces images
python buffer_post.py edit <post-id> --no-images                 # clears images
python buffer_post.py edit <post-id> --text "check" --dry-run    # preview only
```

Find post IDs with `posts` or `--json posts`.

### Download posts

Archive posts to local markdown files with YAML frontmatter (id, dueAt, sentAt, status,
channelId, tags). Same filters as `posts` — `--status`, `--channel`, `--start`, `--end`,
`--year`, `--sort`, `--limit`, `--all`.

```bash
python buffer_post.py download --status sent --all
python buffer_post.py download --status scheduled --limit 20 --dry-run
```

**Date ranges.** `--start` and `--end` take ISO dates and are **both inclusive** — a post
falling exactly on `--end` is included. `--year` is a shortcut for a whole calendar year
and computes the bounds for you (1 Jan 00:00:00 → 31 Dec 23:59:59.999999 UTC), so you
don't have to reason about the boundary:

```bash
python buffer_post.py download --year 2025 --all
python buffer_post.py download --year --all          # the current year
```

`--year` sets the range itself, so it cannot be combined with `--start`/`--end`. All date
filtering matches `dueAt`, so posts without one (most drafts) are not returned by any
date-filtered run.

**Images.** `--include-images` also downloads each attached image next to its markdown
file, sharing the markdown file's name and numbered from `_1` in carousel order:

```
20260814_1315.md        the post
20260814_1315_1.jpg     first image
20260814_1315_2.jpg     second image
20260814_1315_3.png     third image
```

The extension comes from the API's `mimeType`, not the URL — `image/jpeg` → `.jpg`,
`image/png` → `.png`, `video/mp4` → `.mp4`; an unknown or missing type falls back to
`.bin`.

```bash
python buffer_post.py download --status sent --all --include-images
```

**Per-channel folders.** By default every post lands flat in `--output-folder`, so two
posts scheduled at the same minute on different channels collide and only one survives.
`--per-channel` files each post under `<output-folder>/<channel>-<service>/` instead:

```bash
python buffer_post.py download --all --per-channel --include-images
```

```
posts/old/
├── manuel-bogner-linkedin/
│   ├── 20260814_1315.md
│   └── 20260814_1315_1.jpg
├── openresearch-facebook/
│   └── 20260814_1315.md
└── openresearch-com-instagram/
    ├── 20260814_1315.md
    └── 20260814_1315_1.jpg
```

The `-<service>` suffix is not decoration — several channels can share a display name.

**Selecting channels.** Omit `--channel` for every channel, or pass a comma-separated
list:

```bash
python buffer_post.py download --all --per-channel \
  --channel "OpenResearch:linkedin,openresearch_com:instagram" --include-images
```

**Batching.** The Buffer API is rate limited across three windows (100 / 15 min,
250–500 / day, 3,000–15,000 / 30 days). `--batch-size N` processes N posts then waits
`--batch-pause` seconds (default 60), and also spaces out the API pages behind `--all`:

```bash
python buffer_post.py download --all --per-channel --include-images \
  --batch-size 25 --batch-pause 90
```

Every run prints the remaining quota per window, e.g.
`API quota left — 100-in-15min: 70, 250-in-1day: 158, 3000-in-30days: 2908`.

**Everything together** — every post of the current year, per channel, with images,
batched so the run stays inside the API quota:

```bash
python buffer_post.py download --year --all --per-channel --include-images \
  --batch-size 25 --batch-pause 90
```

Add `--dry-run` first to see the plan and the post count without writing anything.

**Resuming.** Existing files are skipped unless `--force`, so an interrupted or
rate-limited download resumes where it stopped — just run the same command again.

Other flags: `--output-folder` (default `posts/old`), `--filename-pattern` (default
`yyyymmdd_HHMM`; tokens `yyyy mm dd HH MM {id}`, case-sensitive — lowercase `mm` is month,
uppercase `MM` is minute), `--force`, `--dry-run`.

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
python buffer_post.py --json download --status sent --limit 20 --per-channel
```

`--json download` reports the planned writes — including `channel`, `channel_service`,
`channel_slug`, `md_path` and each image path — without downloading anything.

## Watermarking downloaded images

`watermark.py` composites a PNG onto images in a folder. It pairs with `download`: the
date filters read the timestamp **encoded in the filename**, which is exactly what
`download` writes.

```bash
python watermark.py --folder posts/old --watermark logo.png --orientation bottom-right
```

Required: `--folder`, `--watermark` (a `.png`), `--orientation` (`top-left`, `top-right`,
`bottom-left`, `bottom-right`). The watermark sits flush against that corner.

**Nothing is overwritten by default.** Results are written next to the source as
`photo_wm.jpg`. Two alternatives:

```bash
--output-folder posts/watermarked   # mirror into a separate tree, subfolders preserved
--in-place                          # overwrite the originals (destructive)
```

Run with `--dry-run` first to see the plan.

**Date range.** `--start`/`--end` filter on the filename timestamp, not the file's mtime,
and are treated as UTC. A bare date snaps to the start of the day for `--start` and the end
of it for `--end`, so this covers exactly one day:

```bash
python watermark.py --folder posts/old --watermark logo.png --orientation top-right \
  --start 2026-08-14 --end 2026-08-14
```

Recognised in filenames: `20260814_1315`, `20260814_131500`, `20260814`,
`2026-08-14_13-15`, `2026-08-14`. Trailing parts are ignored, so `20260814_1315_2.jpg`
matches. Files with no recognisable timestamp are skipped while a date filter is active,
and counted in the summary.

**Nothing is resized unless you ask.** The image keeps its exact dimensions and the
watermark PNG is used at its native size. Resampling softens pixels, so it never happens
implicitly. Two independent flags, both percentages of the thing's own original size:

```bash
--scale 50              # the image, to 50% of its dimensions
--scale-watermark 50    # the watermark, to 50% of its native size
```

Enlarging a small watermark past its native size blurs it — a 143px PNG pushed to 200%
will look soft no matter what. The script warns when you do this; the fix is a
higher-resolution source PNG, not a bigger `--scale-watermark`. If the watermark is larger
than the image it is cropped at the corner, and that is reported too.

**JPEG quality.** `--quality` defaults to `keep`, which re-uses the source file's own
quantization tables. Untouched areas re-encode to nearly the same bytes, so output size
stays close to the original and repeated runs don't compound generational loss. Pass a
number (1–95) only if you deliberately want to re-compress:

```bash
python watermark.py --folder posts/old --watermark logo.png --orientation top-left --quality 92
```

ICC colour profiles, EXIF and the progressive flag are carried across, so colours don't
shift on wide-gamut originals.

Other flags: `--recursive`, `--files` (default `jpg,png`, case-insensitive, dots
optional), `--opacity`, `--margin`, `--suffix` (default `_wm`), `--force`, `--dry-run`.
Full list and more examples: `python watermark.py --help`.

## Notes

- **Channel disambiguation**: When multiple channels share a name, use `name:service`
  syntax (e.g. `"OpenResearch:linkedin"`). See [Naming a channel](#naming-a-channel) for
  quoting names that contain spaces and for passing several channels at once.
- Channel names are matched case-insensitively by ID, name, or display name.
- Tags are resolved by name against tags found on recent posts. Unknown names are passed as raw IDs.
- Local image files are uploaded to a temporary hosting service (0x0.st). You can also pass a public URL directly.
- Times in `slots` output and `--schedule` are in UTC, and so are the filename
  timestamps `watermark.py` filters on.
- **Rate limits**: three windows are enforced at once — 100 / 15 min, 250–500 / day
  (plan-dependent) and 3,000–15,000 / 30 days. Commands print the remaining quota where
  it is useful, and retry automatically on HTTP 429 (up to 3 times, honouring
  `Retry-After`). For large archives use `download --batch-size`.
- Image downloads fetch from the media host directly and do not count against the API
  quota; only GraphQL calls do.
