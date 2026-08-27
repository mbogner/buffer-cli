# Unused API surface — feature backlog

**Read this when** planning a new feature. Shapes and field lists live in
[buffer-api-posts.md](buffer-api-posts.md).

Ordered roughly by value:

1. **`dailyPostingLimits`** — a `limits` command, or a pre-flight check in `post` so
   hitting a channel cap fails fast instead of at publish time.
2. **`metadata`** — first comments (LinkedIn/Instagram/Facebook) and X/Bluesky/Threads
   threading are the biggest missing publishing features.
3. **`aggregatedPostMetrics`** — an analytics/stats command over sent posts.
4. **`saveToDraft` / `needsApproval`** on `createPost` — draft and approval workflows.
5. **`movePostInQueue`** — reorder the queue (experimental).
6. **`tags: TagComparator`** filter on `posts` — real server-side tag filtering instead of
   the current client-side extraction from recent posts.
7. **`createIdea` / `ideas`** — capture-to-Buffer workflow.
