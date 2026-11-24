# pi-advisor (vendored)

[pi-advisor](https://github.com/RimuruW/pi-advisor) 0.3.0 by RimuruW, MIT (`LICENSE`), copied, with ERI changes (marked `SPEC §198/§203`: crash detector, the crash offer to the runner, `execute` refuses while off; SPEC §490: the `advisor:crash-offer` / `advisor:crash-accepted` events of the local CLI offer):
`index.ts` and `src/`. It is the advisor tool of Pi: the executor consults a stronger model for a verdict plus
numbered action items, with a curated transcript and stage detection.

ERI Code loads it with `-e /opt/eri/pi-advisor/index.ts` in every run; its tool is allowlisted only in the runs of a session
whose person turned the advisor on (SPEC §193); with it off the extension only offers it after repeated failures (SPEC §203). The runner writes its `advisor.json` into the session's agent dir (provider `eri`, the
advisor model the person picked, an API model), so every consultation goes through the same egress proxy and
LiteLLM as the executor's own calls; nothing else of this folder is ours. To update: copy the new release over
these files, rerun `code-runner/tests/test_advisor.py`.
