# Buffer API — queries, mutations, payload shapes

Verified against the live schema 2026-08-27.

**Read this before** writing or changing any GraphQL query or mutation payload.
For endpoint/auth/limits/error-model see [buffer-api-core.md](buffer-api-core.md).

## Queries (current full set)

`account`, `channel`, `channels`, `post`, `posts`, `dailyPostingLimits`,
`aggregatedPostMetrics`, `ideas`, `ideaGroups`, `postTemplate`, `postTemplates`.

- **No `tags` query exists** — tags are extracted from recent posts (scheduled + sent,
  100 each). `Tag` fields: `id`, `name`, `color`, `colorName` (`TagColorName` enum,
  16 values), `isLocked`.
- **`aggregatedPostMetrics`** (2026-06-11) and **`dailyPostingLimits`** (2026-03-16) are
  unused by this CLI.
- **`ideas` / `ideaGroups`** (2026-06) unused. Ideas-as-draft-source is in beta.
- **`postTemplates`** is Preview/experimental — do not depend on it.

## Mutations (current full set)

`createPost`, `editPost`, `deletePost`, `movePostInQueue`, `createIdea`,
`createPostTemplate`, `updatePostTemplate`, `deletePostTemplate`.

- **`createPost(input: CreatePostInput!)`** → `PostActionPayload!`. Required: `channelId`,
  `mode` (`ShareMode`: `addToQueue`, `customScheduled`, `shareNext`, `shareNow` —
  `recommendedTime` was **removed** 2026-06-09), `schedulingType` (`SchedulingType`:
  `automatic` | `notification`). Optional: `text`, `dueAt` (ISO 8601 UTC), `tagIds`,
  `assets`, `metadata`, `saveToDraft`, `needsApproval` (default `false`), `aiAssisted`,
  `source`, `ideaId`, `draftId`.
- **`editPost(input: EditPostInput!)`** → `PostActionPayload!` (added 2026-04-22). Same
  field set plus `id` and `approvalChange` (`request` | `revert`). `mode` and
  `schedulingType` are now **optional** (were required until 2026-07/08).
- **`deletePost`** → `DeletePostSuccess { id }` or `VoidMutationError { message }`.
- **`movePostInQueue(input: { id, position })`** with `QueuePosition` = `top` | `bottom` —
  **experimental**, unused by this CLI.

## Assets — BREAKING SCHEMA CHANGE (2026-05-12)

`AssetsInput` was **deleted**. `CreatePostInput.assets` / `EditPostInput.assets` /
`ThreadedPostInput.assets` are now `[AssetInput!]!` (default `[]`), where `AssetInput`
is a `@oneOf` of:

```graphql
assets: [
  { image: { url: "https://…/photo.jpg", thumbnailUrl: "…", metadata: {…} } }
  { video: { url: "https://…/clip.mp4", metadata: { thumbnailOffset: 2000 } } }
  { document: { url: "…", title: "…", thumbnailUrl: "…" } }
]
```

In this codebase every asset payload comes from `build_assets()`. Do not hand-roll one.

- `ImageMetadataInput`: `altText` (**non-null** — required if you pass metadata at all),
  `animatedThumbnail`, `userTags`, `dimensions` (deprecated 2026-07-27).
- `VideoMetadataInput`: `thumbnailOffset` (ms), `title`.
- `AssetInput.link` is **deprecated** (2026-08-17) — use per-network
  `metadata.*.linkAttachment` instead. Link attachments and non-empty asset arrays are
  mutually exclusive.
- **No upload endpoint.** URLs must be public, direct, HTTPS and stable until publish time
  — never S3/Cloudinary pre-signed or expiring URLs. Buffer recommends Cloudinary or
  Cloudflare R2. This CLI uploads local files to `0x0.st` as a workaround. "Image assets
  for API" is the top-voted roadmap request (still only *Exploring*).
- **Reading** assets back uses the `Asset` **interface** (`ImageAsset` / `VideoAsset` /
  `DocumentAsset`): `id`, `type`, `mimeType`, `source` (the URL — **not** `url`),
  `thumbnail`.

## `metadata` — per-network options (unused by this CLI)

`CreatePostInput.metadata: PostInputMetaData` has one field per network: `bluesky`,
`facebook`, `google`, `instagram`, `linkedin`, `mastodon`, `pinterest`, `threads`,
`tiktok`, `twitter`, `youtube`. Notable contents:

- Threads: `twitter.thread`, plus Bluesky/Threads/Mastodon threading. Thread items are
  `ThreadedPostInput { text, assets, metadata }`.
- First comments: `linkedin.firstComment`, `instagram.firstComment`, `facebook.firstComment`.
- `instagram`: `type` (`PostType` — story/reel/post), `shouldShareToFeed`, `geolocation`,
  `stickerFields`, `link`.
- `linkedin`: `annotations`, `linkAttachment`.
- `isAiGenerated` on `instagram`, `twitter`, `youtube`, `tiktok`.
- `pinterest` board attachment, `tiktok.title`, `mastodon.maxCharacters`.

## Filters — `PostsFiltersInput`

Live: `channelIds`, `status` (`PostStatus`: `draft`, `error`, `needs_approval`,
`scheduled`, `sending`, `sent`), `dueAt` / `createdAt` (`DateTimeComparator { start, end }`),
`dueAtPresence` (`present` | `absent`), `tags` (`TagComparator { in, isEmpty }`),
`postTypes` (experimental).

**Deprecated — do not use**: `startDate`, `endDate` (use the field-specific
`DateTimeComparator`s), `tagIds` (use `tags: TagComparator`).

`DateTimeComparator` bounds are **both inclusive** — verified live 2026-08-27: a query with
`start == end == 2026-01-13T07:00:00Z` returns the posts due exactly at that instant. So a
calendar year ends at `12-31T23:59:59.999999Z`, not the next `01-01T00:00:00Z`
(`resolve_date_range()` does this). The filter targets `dueAt`, so posts without one —
most drafts — never match a date-filtered query; use `dueAtPresence` if you need those.

## Other schema notes

- `Channel.postingSchedule`: array of `{ day, times: ["HH:MM"], paused }`. Drives `slots`.
- `Account.organizations` returns `[Organization!]!`; `Organization` implements the
  `AccountOrganization` interface (changed 2026-02).
