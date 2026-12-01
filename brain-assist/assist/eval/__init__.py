# SPDX-License-Identifier: AGPL-3.0-only
"""Answer-quality eval of ERI, on demand only (SPEC §162).

    docker exec -w /app brain-assist python -m assist.eval run [--set NAME] [--compare RUN_ID]

The MECHANISM lives here; the owner's questions and expected answers are DATA
on the server (`EVAL_DIR`, default `<DATA_DIR>/eval/cases/<set>.json|yaml`),
never in the repository. `example_cases.json` shows the format with generic
cases. Runs are saved under `EVAL_DIR/runs/`.
"""
