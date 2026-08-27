# Buffer API — transport, auth, limits

Verified against the live schema 2026-08-27 (introspection + developers.buffer.com).

**Read this before** touching `graphql_request()`, auth, retry logic, or pagination.
For query/mutation payload shapes see [buffer-api-posts.md](buffer-api-posts.md).

## Official docs

- Getting started: https://developers.buffer.com/guides/getting-started.html
- Full reference: https://developers.buffer.com/reference.html (types anchored as `reference.html#type/CreatePostInput`)
- Changelog: https://developers.buffer.com/changelog.html — **check before changing any mutation**; the schema moves weekly
- Roadmap: https://developers.buffer.com/roadmap.html
- Interactive explorer: https://developers.buffer.com/explorer.html
- Media hosting: https://developers.buffer.com/guides/hosting-media.html

Buffer also ships an **official MCP server** (Released per the roadmap; the schema has
`ConnectedAppCategory.mcp`). It exposes the same operations as tools — `list_channels`,
`create_post`, `edit_post`, `get_aggregated_post_metrics`, `introspect_schema`,
`execute_query` / `execute_mutation`. Handy for schema-drift checks without hand-writing
curl; it does not replace this CLI.

## Transport & auth

- **GraphQL only** — endpoint `https://api.buffer.com`, POST with `Authorization: Bearer <token>`.
- Two auth models: **API key** (account-scoped, covers all orgs/channels — what this CLI
  uses) and **OAuth 2.0 Authorization Code + PKCE** (PKCE mandatory). OAuth access tokens
  live 3600s; refresh tokens are **single-use** — each refresh returns a new one and
  invalidates the old.
- OAuth scopes: `posts:read`, `posts:write`, `ideas:read`, `ideas:write`, `account:read`,
  `account:write`, `offline_access`.
- **Organization ID required** for `channels`, `posts`, `ideas` queries. Auto-detected:
  first org with channels, or pin via `BUFFER_ORG_ID`.

## Rate & complexity limits

- Three windows, all enforced: **100 / 15 min**, **250–500 / 24 h** (plan-dependent),
  **3,000–15,000 / 30 days**.
- Every response carries `RateLimit` / `RateLimit-Policy` headers per window: `r` remaining,
  `t` seconds to reset, `q` quota, `w` window seconds, `pk` partition key.
- On 429: `extensions.window` says which window blew (`15m` / `24h` / `30d`) and a
  **`Retry-After`** header (seconds) is set. Only `Retry-After` is documented; the
  non-standard `retryAfter` is a fallback. The script retries up to 3 times.
- Query complexity caps: max cost 175,000 (scalar 1 pt, object 2 pts, ×1.5 per nesting
  level), max depth 25, max 30 aliases, max 50 directives, max 15,000 tokens.

The header is lowercase `ratelimit`, sent once per window; `requests` joins the repeats
with `", "`:

```
"100-in-15min"; r=80; t=844, "250-in-1day"; r=168; t=85442, "3000-in-30days"; r=2918; t=2591042
```

`_record_rate_limit()` parses every response into `_RATE_LIMIT`; `rate_limit_summary()`
renders the one-line headroom report and `rate_limit_remaining()` returns the tightest
window. Only GraphQL calls consume quota — image downloads hit the media host directly.
`download --batch-size` spaces out both the page fetches and the file writes.

## Pagination

Cursor-based, forward-only:

```
posts(first: Int, after: String, input: PostsInput!)
  → edges { node } + pageInfo { hasNextPage endCursor startCursor hasPreviousPage }
```

`hasPreviousPage` is always `false`. Max page size 100 (server-enforced for third-party
clients); docs suggest 20–50.

## Error handling

Dual model, both under HTTP 200:

- **Typed mutation errors** live in `data` as union members. Always spread
  `... on MutationError { message }` as a catch-all so new error types don't break the
  client. `MutationError` is an **interface**, not a union member — spreading it over a
  union is valid and matches every current error type. Members: `InvalidInputError`,
  `LimitReachedError`, `NotFoundError`, `UnauthorizedError`, `UnexpectedError`,
  `RestProxyError { message code }`, `VoidMutationError`. Success side is
  `PostActionSuccess` / `DeletePostSuccess`.
- `RestProxyError.code` must be spread separately — `code` exists only on that type.
- **Non-recoverable errors** land in the top-level `errors` array with `extensions.code`:
  `UNAUTHORIZED`, `FORBIDDEN`, `NOT_FOUND`, `UNEXPECTED`, `RATE_LIMIT_EXCEEDED`.
