## T07

Consolidate the Colab bootstrap and add CI.

Context
- Colab now ships Python 3.13, but IndexTTS requires `<3.12`. The notebook install path fails.
- Three bootstraps disagree on config values and emotion vector length.
- `ruff` currently reports 26 findings; there is no CI.

Requirements
- Rewrite `notebooks/colab_indextts_render.ipynb` so setup creates a Python 3.11 environment
  with `uv venv --python 3.11` and installs into it. Remove the system-Python pip path.
- Make the notebook read one config file; delete every code cell that rewrites config values.
- Remove `notebooks/colab_quick_runner.ipynb` and `scripts/colab_run.py`, or reduce them to a
  short deprecation pointer to the single notebook. Prefer deletion.
- Add `.github/workflows/ci.yml`: `uv sync --extra dev`, `pytest -q`, `ruff check`.
- Fix the remaining ruff findings in `audiobook_pipeline`, `tests`, and scripts. Do not add
  blanket ignores; narrow per-line ignores are acceptable with a reason.

Acceptance
- The notebook's first install cell uses Python 3.11 and runs on current Colab.
- Only one config writer exists in the repository.
- CI workflow is valid YAML and the commands pass locally.
- `uvx ruff check audiobook_pipeline tests` passes.

Constraints
- Do not change model weights or upstream IndexTTS.
- Do not add new notebooks.
