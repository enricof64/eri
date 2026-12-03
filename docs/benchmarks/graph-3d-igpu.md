# 3D graph frame rate: Intel integrated GPU versus a software renderer

Question: can headless Chromium render the dashboard's 3D graph on the host's integrated GPU, and how many frames per second does it get compared with the
software renderer the screenshots and tests use? (SPEC §808.12.) Date: 2026-12-02.

## Setup

- GPU: Intel UHD 770 (Raptor Lake-S, PCI id `8086:a780`), render node `/dev/dri/renderD129` (= `/dev/dri/by-path/pci-0000:00:02.0-render`). The NVIDIA cards were not given to the test.
- Browser: Chromium 140 headless shell from the `mcr.microsoft.com/playwright:v1.55.0-noble` image (Mesa 25.0.7 with the `iris` driver inside), run in a throw-away container
  (`--cpus 6 --memory 8g`, `nice -n 15`, host network so it can reach a local test server) that is given **only** the Intel render node as `/dev/dri/renderD128`.
  The container was removed after each measurement; each run lasted about two minutes. The services that share the iGPU (media server, photo machine learning) were not stopped and were not monitored while it ran; only their restart counts were read afterwards (0, unchanged, started days earlier). This is not a load test of them.
- Flags, iGPU: `--use-gl=angle --use-angle=gl-egl --ignore-gpu-blocklist --enable-gpu-rasterization --disable-gpu-vsync --disable-frame-rate-limit`.
  WebGL2's `UNMASKED_RENDERER_WEBGL` reported `ANGLE (Intel, Mesa Intel(R) Graphics (RPL-S), OpenGL ES 3.2)`.
- Flags, software: `--use-gl=angle --use-angle=swiftshader --enable-unsafe-swiftshader` (renderer `ANGLE (Google, Vulkan 1.3.0 (SwiftShader Device (Subzero)))`), same container, same image.
- Page: the dashboard's Graph tab from this branch, 3D on, perf guard off, 1500×900, the real snapshot (5,108 nodes / 7,071 links) served by a local read-only proxy. The layout was computed once and **restored** for every
  measurement (the engine is stopped, so this measures rendering and the per-frame JavaScript, not the physics). The node count is the «Max nodes» setting (`All`, 3,000, 1,000: the best connected nodes).
- Measure: `requestAnimationFrame` callbacks counted over 8 s after the view had settled; the worst single frame is the longest gap between two callbacks.

## Results (frames per second)

| nodes | iGPU run 1 | iGPU run 2 | worst frame (ms) | SwiftShader |
|---|---|---|---|---|
| 5,108 (All) | 38.0 | 35.5 | 67 / 131 | 3.4 |
| 3,000 | 68.9 | 62.6 | 50 / 51 | 4.4 |
| 1,000 | 172.1 | 194.1 | 30 / 17 | 7.7 |

Container CPU while measuring (docker stats, one sample each): iGPU ≈ 2.2 cores, SwiftShader ≈ 6.0 cores (the cap).

## Reading

- The integrated GPU makes the 3D view usable headless (about 5-9× SwiftShader at 5,108 nodes, 15-25× at 1,000). The 20 fps guard of §808.8 would not fire on it at any of the three sizes.
- The two iGPU runs differ by up to ~10%; two runs are not a confidence interval.
- The frame is mostly **not fill-bound**: at a third of the pixels (1000×450, 5,108 nodes, one run) it ran at 42.1 fps against 35.5-38.0 at 1500×900. The likely limiter (an inference, not a profile) is the per-object cost: one mesh per node and one line object per link is ~12,000 draw calls a frame at 5,108 nodes, driven by one JavaScript thread (the container used ~2.2 cores). Throughput scales roughly inversely with node count, which is the signature of a per-object cost. Instanced rendering is the proposal in §808.9.
- ANGLE on Vulkan (`--use-angle=vulkan`, the Intel ANV driver is in the image) is not usable headless: it needs window-system surface extensions and Chromium silently fell back to SwiftShader (the reported renderer shows it).

## What is a realistic frame rate on a normal user device?

Not measured. The only hardware tested is a high-end desktop CPU with an integrated GPU. A mid-range laptop or a phone has a slower JavaScript thread, which is what limits this scene, so
its numbers will be lower than the iGPU column here; the guard (20 fps floor, per-device cap, «Try drawing more nodes») exists for that reason. Any figure for a real device needs a run on that device.

Reproduce: `docs/benchmarks/` does not ship the harness; it is a 40-line Playwright script that opens the Graph tab with `graph3d:settings:v1` set to `{"enabled":true,"perfGuard":false,"allNodes":true}` (or `maxNodes`) and counts `requestAnimationFrame` for 8 s.
