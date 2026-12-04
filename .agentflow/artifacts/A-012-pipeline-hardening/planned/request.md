# Request

Owner message (verbatim, 2026-12-04):
> 你覺得我要怎麼優化這個 index podcast 生成的專案呀

Then:
> prepare-tasks

## Prepared scope

Turn the accepted P0-P2 recommendations into an executable queue for this repository.

1. Correctness: remove the silent IndexTTS fallback, make final writes atomic, and
   detect clipping/silence in validation.
2. Resume correctness: keep validation thresholds out of the generation identity so
   tuning a check no longer re-renders valid chunks.
3. Throughput: add batch rendering with a single model load and incremental export.
4. Quality: add optional loudness normalization and a voice audition command.
5. Workflow: add a publish command and consolidate the Colab/CI entry points.

## Constraints

- Preserve existing manifests, audio, and unrelated worktree edits.
- No new runtime dependencies beyond what is already declared; ffmpeg/ffprobe CLI is available.
- Keep diffs small and reversible; every task ends with tests.
- Local commits only. No push, no publication, no R2 upload during this run.
- User-facing output language: zh-TW. Machine-facing prompts and code stay English.

## Out of scope

- Re-rendering the existing audiobook.
- Migrating agentflow configuration (tracked as an execution prerequisite, not a task).
