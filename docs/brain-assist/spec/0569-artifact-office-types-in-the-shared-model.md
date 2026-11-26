## 569. Artifacts: `docx`, `xlsx`, `pptx` in the shared model (2026-11-26, branch `refactor/chat-office-labels`)

Closes the open point of 435.4: `ArtifactType` (`:core:model`) gains `DOCX`, `XLSX`, `PPTX`, so Android and iOS show the right label and icon for the Office files ERI creates instead of the generic «Artifact».

### 569.1 What changed
- Labels (en / it): Word, Excel, PowerPoint (`artifact_type_docx|xlsx|pptx`), in the card label and the artifacts area.
- Icons: Description (Word), TableChart (Excel), Slideshow (PowerPoint); the panel page maps the same.
- Download: unchanged. `binary:true` from the server already makes the button work (`ArtifactViewerModel`); nothing there depends on the enum.
- Tests: the three types parse (case-insensitive); unknown types and null still give `null` (generic «Artifact»).

### 569.2 Differences, on purpose
Only the three Office types look different (label and icon); every other type is untouched.
