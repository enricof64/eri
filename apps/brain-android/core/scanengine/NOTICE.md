# Notice for `:core:scanengine`

The Kotlin files in `src/` are derived from OpenScan (https://github.com/alexeygrigorev/openscan), Copyright 2026 Alexey Grigorev,
licensed under the Apache License 2.0, through the fork https://github.com/enricof64/Scan. They are used here under that licence:
each file keeps its `SPDX-License-Identifier: Apache-2.0` line, the original copyright line and a note that it was modified.
The text of the licence is in `LICENSES/Apache-2.0.txt` at the repository root. The rest of the repository is MPL-2.0.

Modifications for ERI Files: package renamed; the learned second-opinion detector, the debug archive and every network, database and UI
dependency of the fork removed; `FilterPixels.pickAuto` returns a small own enum; `ScanPipeline.deskew` fills the corners it uncovers
with white; the post-capture refinement no longer takes a detector strategy.

Dependency: OpenCV for Android 5.0.0.1 (Apache-2.0).
