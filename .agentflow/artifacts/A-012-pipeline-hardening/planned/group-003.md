## T04

Add batch rendering with one model load and incremental export.

Context
- Each `audiobook render` invocation constructs the model, costing roughly 1-2 minutes.
  A 13-chapter book pays that cost 13 times.
- Output exists only on the machine that renders it. A recycled Colab VM loses all work.

Requirements
- Add `audiobook render-batch` accepting multiple `--script` values or `--script-dir` plus a
  glob. It must construct the backend once and reuse it for every chapter.
- Keep per-chapter manifests and resume behavior identical to `render`.
- Add `--sync-dir DIR`. After each validated chunk, atomically copy the chunk WAV and the
  updated manifest into `DIR/chunks/` and `DIR/`; after each chapter, copy the final WAV and
  manifest. A dead host must lose at most one chunk.
- Fail fast: stop on the first chapter error and exit non-zero. Never report batch success
  when any chapter failed.

Acceptance
- A fake backend records exactly one construction for a three-chapter batch.
- `--sync-dir` receives every chunk and the final artifacts.
- A failing chapter aborts the run with a non-zero exit.
- The existing suite passes.

Constraints
- No parallel chapter rendering in this task.
- Preserve the existing single-chapter CLI.
