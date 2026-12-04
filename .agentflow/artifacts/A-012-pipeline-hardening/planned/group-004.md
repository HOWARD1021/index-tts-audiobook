## T05

Add optional loudness normalization and a voice audition command.

Context
- The current render had 0.478% clipped samples and no loudness target.
- Choosing a narrator voice required four manual Colab renders.

Requirements
- Add `--normalize` to `render` and `render-batch`. Apply it once to the concatenated final
  WAV, not per chunk: EBU R128 target -16 LUFS, true peak limiter at -1 dBTP, mono.
  Prefer ffmpeg `loudnorm` plus `alimiter` through subprocess; keep numpy fallbacks out.
- Add `audiobook audition --script <short.md> --voice <wav> [--voice ...] --output-dir DIR`.
  Render the same sample for each voice, write one WAV per voice, and emit `audition.json`
  with duration, peak, RMS, clipping ratio, and elapsed seconds.
- Return non-zero when any voice fails.

Acceptance
- Normalized output is within 0.5 LU of -16 LUFS and never exceeds -1 dBTP.
- Audition renders N voices and writes N WAVs plus the JSON report.
- Tests use a fake backend and a synthetic audio fixture.
- The existing suite passes.

Constraints
- Normalization is opt-in; default output is unchanged.
- No new Python dependencies.
