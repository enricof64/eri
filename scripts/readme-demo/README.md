# README demo recording

`record.sh` regenerates `docs/assets/ui-demo.gif`, the 30-second tour at the top of the Quickstart in the main README.

What it does, on a machine with Docker (Linux, Compose v2), git and network access:

1. extracts a clean copy of the repository (`git archive HEAD`) and starts a throw-away Compose project (`eri-demorec`,
   its own network, `127.0.0.1` ports from 28000, user `alice`) with the documented `./install.sh -y --pull`;
2. runs `stub_llm.py` as the model endpoint: a scripted stand-in (`demo-script.json`) so the recording needs no GPU, no
   API key and gives the same answers every time. Only the model is scripted: saving and recalling the memory are the
   server's own, and `record.py` stops if the recall does not find the memory it just saved;
3. drives the real dashboard in headless Chromium (Microsoft's Playwright image; Playwright and Pillow are installed
   INSIDE the container, nothing on the host), then renders the frames into a GIF;
4. removes everything it created.

```bash
scripts/readme-demo/record.sh            # whole run, about 2 minutes, writes docs/assets/ui-demo.gif
scripts/readme-demo/record.sh up         # only the stack, to develop record.py against it
scripts/readme-demo/record.sh record     # only the recording (stack already up)
scripts/readme-demo/record.sh down       # clean up
DEMO_OUT=/tmp/out scripts/readme-demo/record.sh   # write somewhere else
```

Run it again when the first-run flow, the interview or the Today page change visibly. `DEMO_PROJECT`, `DEMO_PORT_BASE`,
`DEMO_WORK`, `DEMO_CPUS` and `PW_IMAGE` change the project name, the ports, the scratch folder, the CPU limit and the
browser image. It never touches another Compose project.
