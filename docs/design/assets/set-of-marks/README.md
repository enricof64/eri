# Set-of-Marks prototype (design experiment, not production code)

Companion of `docs/design/2026-11-15-vision-action-set-of-marks.md`.

- `som.js` – in-page collector (one frame): visible, unoccluded interactive things, bbox + a safe click point.
- `mark.py` – browser side: runs `som.js` in every frame, adds frame offsets, tags elements with a random attribute.
- `render.py` – Pillow side: badges/outlines, and a labelled grid for canvas UIs.
- `pages/` – 13 synthetic pages (no external resources). `tasks.json` – 15 tasks with the expected outcome.
- `worker.py` – runs inside the `browser-agent` image (Playwright + Chromium, `--network none`): `prepare`, `act`, `oracle`.
- `run_eval.py` – host side: builds the prompts, asks a local OpenAI-compatible vision endpoint, writes the answers.
- `results.json` – the numbers quoted in the document.

Run (from this folder; `IMG` is the browser-agent image, `OUT` a scratch folder):

    docker run --rm --network none --user 0 --entrypoint python -v $PWD:/som:ro -v $OUT:/out $IMG /som/worker.py prepare /out/prep
    python3 run_eval.py $OUT/prep $OUT/answers.json http://localhost:9292/v1 qwen38-27b
    docker run --rm --network none --user 0 --entrypoint python -v $PWD:/som:ro -v $OUT:/out $IMG /som/worker.py act /out/answers.json /out/result.json
    docker run --rm --network none --user 0 --entrypoint python -v $PWD:/som:ro -v $OUT:/out $IMG /som/worker.py oracle /out/oracle.json

`worker.py` imports `browser_agent.snapshot` from `/app` of the image: the DOM-only condition runs the real reading script.
