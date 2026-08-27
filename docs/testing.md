# Verifying changes

No unit tests. Everything is verified against the live Buffer API. Each call counts
against the 15-min rate limit (100 requests) — see [buffer-api-core.md](buffer-api-core.md).

**Read this before** claiming a change works.

## Smoke suite

```bash
python buffer_post.py channels
python buffer_post.py tags
python buffer_post.py posts --status scheduled --limit 3
python buffer_post.py slots --channel "OpenResearch:linkedin"
python buffer_post.py post --channel "OpenResearch:linkedin" --text "test" --dry-run
python buffer_post.py edit <post-id> --text "updated" --dry-run
python buffer_post.py download --status scheduled --limit 2 --dry-run
python buffer_post.py --json channels
```

`--dry-run` never hits the API for the mutation itself, so it proves payload *construction*
only, not that the server accepts it. Use the probe below for that.

## Payload-shape probe (creates nothing)

A bogus `channelId` still exercises variable coercion server-side. A `"Channel not found"`
reply means the shape is valid; a `Variable "$input" got invalid value …` error means it
is not. Safe to run — coercion fails or the channel lookup fails, either way no post is
created.

```bash
curl -s https://api.buffer.com -H "Authorization: Bearer $BUFFER_API_KEY" \
  -H 'Content-Type: application/json' -d '{
    "query": "mutation C($input: CreatePostInput!){ createPost(input:$input){ ... on MutationError { message } } }",
    "variables": {"input": {"channelId":"000000000000000000000000","text":"probe","schedulingType":"automatic","mode":"addToQueue","assets":[{"image":{"url":"https://example.com/a.jpg"}}]}}
  }'
```

## Schema-drift check

Introspect instead of guessing:

```bash
curl -s https://api.buffer.com -H "Authorization: Bearer $BUFFER_API_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"query":"{ __type(name:\"CreatePostInput\"){ inputFields(includeDeprecated:true){ name isDeprecated } } }"}'
```

Swap the type name for `AssetInput`, `EditPostInput`, `PostsFiltersInput`, etc. To list
every operation: `__type(name:"Query")` / `__type(name:"Mutation")` with
`fields(includeDeprecated:true){ name isDeprecated }`.
