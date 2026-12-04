## T06

Add a publish command for private podcast feeds on Cloudflare R2.

Context
- Publishing was done ad hoc: manual M4A transcode, a hand-written feed, and direct
  `wrangler r2 object put` calls with no prefix support or idempotency.

Requirements
- Add `audiobook publish` with `--audio`, `--title`, `--author`, `--desc`, `--cover`,
  `--bucket`, `--prefix`, `--public-base`, `--bitrate`, `--skip-upload`.
- Produce AAC 64k mono M4A, a 1400x1400 cover, and an RSS 2.0 feed with correct language,
  category, enclosure length, MIME type, stable GUID, and `itunes:duration`.
- Upload every object under `<prefix>/` using wrangler with `--remote` and explicit
  content types. Verify each public URL returns 200 and the expected Content-Length.
- Idempotent: skip an upload when the remote size already matches and `--force` is absent.
- `--skip-upload` writes the artifacts locally and prints the feed path.

Acceptance
- A `--skip-upload` run on a fixture produces a valid feed whose URLs include the prefix.
- Feed XML parses and every enclosure length matches the file size.
- Upload paths are covered by unit tests with a fake runner.
- The existing suite passes.

Constraints
- Never upload without an explicit `--prefix`; refuse an empty prefix.
- No credentials in the repository or feed.
