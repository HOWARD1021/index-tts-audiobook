## T03

Separate generation identity from validation thresholds.

Context
- `runner.py` includes `max_seconds_per_char` in the run identity. Changing that validation
  threshold invalidates every validated chunk even though the audio is unaffected.
- The current `_identity_matches` discards all prior records on any mismatch.

Requirements
- Split the manifest identity into `generation` (backend, language, sampling parameters,
  prompt hash, model identity, chunking, emotion) and `validation` (duration and audio-safety
  thresholds).
- Chunk reuse must compare only `generation` fields plus the chunk text/markup hashes.
- Legacy manifests: when the old identity matches except `max_seconds_per_char`, treat the
  chunks as compatible and migrate the manifest in place on the next successful run.
- Record model identity as a hash of `config.yaml` plus the size/mtime of checkpoint files,
  not just the directory path.

Acceptance
- Changing `max_seconds_per_char` reuses all validated chunks.
- Changing the prompt, model files, or sampling parameters still invalidates them.
- Legacy manifest migration is covered by a test.
- The existing suite passes.

Constraints
- Do not silently drop unknown manifest keys from older versions.
