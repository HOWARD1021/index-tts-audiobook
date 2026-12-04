## T01

Remove the silent IndexTTS fallback and record runtime identity.

Context
- `audiobook_pipeline/backends.py` imports `indextts.infer_v2_5` and silently falls back to
  `indextts.infer_v2` when the first import fails. The manifest still records
  `backend: "indextts-2.5"`, so audio from the older model can be reused as 2.5 output.
- Evidence: `.agentflow/artifacts/A-011-colab-backend-review/cross-check-report.md` finding F1.

Requirements
- Import only `indextts.infer_v2_5.IndexTTS2`. If unavailable, raise RuntimeError naming the
  project root and the missing module.
- Record the loaded inference module (`__name__`, `__file__`) and the installed `indextts`
  version in the run identity so a runtime swap invalidates chunk reuse.
- Do not download weights or install packages at import time.

Acceptance
- A project root containing only `infer_v2.py` fails with an actionable error.
- A valid 2.5 root still renders, and its manifest identity includes the inference module.
- The existing suite passes.

Constraints
- Do not change audio output.
- No new dependencies.

## T02

Make the final write atomic and add audio safety metrics.

Context
- `audiobook_pipeline/audio.py` writes the concatenated WAV directly to the target, so an
  interruption can leave a plausible-looking partial file.
- `validate_wav` checks format, duration, and finiteness only. It cannot detect clipping,
  DC offset, or long silence. A test render had 30% clipped samples and passed validation.

Requirements
- Write the final WAV to a sibling `.partial` file, fsync where practical, then `os.replace`.
  Remove the partial on failure.
- Extend `AudioValidation` with peak dBFS, RMS dBFS, clipping ratio, DC offset, and longest
  silence. Keep existing fields and semantics compatible.
- Add configurable thresholds. Clipping above 0.1% of samples is an error; long silence and
  DC offset are warnings. Wire the thresholds through `config.py` and `config/default.toml`.
- `audiobook validate` prints the metrics; `render` persists them in each chunk record and
  in the final manifest.

Acceptance
- An interrupted write leaves no target file.
- A clipped fixture fails validation with a clipping error.
- A clean fixture passes and reports metrics.
- The existing suite passes.

Constraints
- No new dependencies; numpy/soundfile are enough.
- Do not re-encode clean audio.
