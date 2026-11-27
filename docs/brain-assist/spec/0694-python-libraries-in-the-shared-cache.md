## 694. More Python libraries in the shared cache for ERI Chat's python tool (2026-11-27, branch `feat/shared-python-libs`)

**Why.** The admin asked to widen the shared Python library (§135) used by ERI Code sessions and by the `python` tool of ERI Chat (§158). Until now the tool had numpy, pandas, matplotlib, numpy-financial, openpyxl, dateutil, tzdata: no scientific/symbolic/statistics, no PDF/Word/PowerPoint, no units. One cache serves both consumers; nothing is vendored in the repository.

### 694.1 The set (16 packages in `toolchains.yaml`, `python.wheels`)

| Area | Packages (import name) | Licence |
|---|---|---|
| Scientific, symbolic, statistics | `scipy`, `sympy`, `statsmodels`, `scikit-learn` (`sklearn`), `networkx`, `seaborn` | BSD-3 (SymPy BSD, seaborn BSD) |
| Units, tables, text | `pint`, `tabulate`, `beautifulsoup4` (`bs4`), `lxml` | BSD-3, MIT, MIT, BSD-3 |
| Documents | `pypdf` (read PDF), `reportlab` (write PDF), `python-docx` (`docx`), `python-pptx` (`pptx`), `xlsxwriter` | BSD-3, BSD, MIT, MIT, BSD-2 |
| Dates | `python-dateutil`, `tzdata` (already pulled in by pandas, now explicit) | Apache-2/BSD, Apache-2 |

Transitive wheels come with them (`pip download` resolves dependencies): mpmath, joblib, threadpoolctl, patsy, formulaic, narwhals, soupsieve, flexcache, flexparser, platformdirs, charset-normalizer, wrapt, cloudpickle, interface-meta, typing_extensions, all MIT/BSD/Apache. All licences are permissive: no copyleft, nothing to decide for `THIRD_PARTY_NOTICES.md` (it covers what is declared in requirements files and baked in images; these are runtime wheels of an operator's cache, not declared dependencies). scipy/numpy wheels carry OpenBLAS and libgfortran (GCC runtime exception) inside, as the numpy already cached does.

**Checks done for every package** (pip's resolver with `--only-binary=:all:`, cp311..cp314, `manylinux2014/2_17/2_28_x86_64`, whole set at once and each package alone): a wheel exists for **each** of 3.11, 3.12, 3.13, 3.14, with all its dependencies, none sdist-only. A package without a 3.14 wheel would make `failed` non-empty in the filler for every refresh, so such a package is not added. None of the 16 needs the network at run time. Caveat for the model: `seaborn.load_dataset()` downloads sample data, so it does not work offline (the tool says «no network»).

**Not added** (on purpose): `pandas`-adjacent heavies (`polars`, `pyarrow`: large, no use case yet), `torch`/`tensorflow`/`xgboost` (hundreds of MB to GB, not «everyday»), `pdfplumber`/`pymupdf` (pypdf is enough for text; PyMuPDF is AGPL/commercial: not a thing to bundle silently), `plotly` (needs a browser for images), `openpyxl` alternatives already covered. Add later in the yaml if needed.

### 694.2 Cost

Measured from the PyPI file sizes of the resolved set: **about +77 MB of wheels per Python version, ~+310 MB per generation** (4 versions); the wheels item today is ~400 MB per generation, so ~710 MB. With `--keep 3` generations on disk (wheels items are separate copies, deduplicated only when the key is equal) the worst case is ~+1 GB on `/mnt/cache` (233 GB free at 2026-11-27, 76% used). Far below the 3 GB budget, nothing had to be cut. Installed environment of the python tool (`state/python/env/<key>/site`, today 255 MB, two kept): about +400 MB unpacked each (scipy ~110 MB, sympy ~70, scikit-learn ~60, statsmodels ~40, lxml ~15, others small), so ~650 MB each, ~1.3 GB for two. Imports are lazy: a run that only needs numpy does not pay for scipy; the sandbox memory limit (`CODE_PYTHON_MEM` 1536m) is unchanged.

### 694.3 What changes in the code

- `code-runner/toolchains/toolchains.yaml`: the 16 packages (+ the two dates ones), commented as «ERI Chat's python tool».
- `code_runner/config.py`: the **default** `CODE_PYTHON_PACKAGES` (dataclass and env default) lists them too. This matters: `pyexec.wanted()` installs only names that are both in the cache and in this list, so the yaml alone would add nothing to the tool. The deployed `CODE_PYTHON_PACKAGES`, if the operator ever set it explicitly in the compose, must be extended (the default is used when unset; today it is not set). `docs/operate/configuration*.md` updated.
- `python_tool.py` description: one line of import names (`scipy, sympy, statsmodels, sklearn, networkx, matplotlib, seaborn, pint, openpyxl, xlsxwriter, pypdf, reportlab, docx, pptx, bs4, lxml, tabulate, dateutil`) after numpy/pandas; about 50 more tokens in the `# Tools` block (estimate, not measured with the Qwen tokenizer), constant, so the prefix is cached after the first turn (it changes once at deploy; `golden_python_tool.json` updated). The hint and ability are unchanged.
- The environment key of `pyexec` covers the generation and the package list: the next run after the deploy builds a new environment once (a few seconds plus the install), the previous stays as the second of two kept.

### 694.4 How to apply (operator) and roll back

- **Apply.** Nothing runs by itself. After the PR is merged and the `code-runner` image redeployed (new default package list), the next weekly toolchains fill (`/mnt/cache/appdata/eri-toolchains/update.sh`, which uses the filler and the manifest of the latest `main`) downloads the new wheels into a new generation (`wheels-<key>`) and flips `current` atomically; running sessions keep the old one. The fill is long (Gradle warm caches); to refresh only Python (uv, interpreters and wheels) the filler takes `--only python` (not run here). Until the fill, the tool works with what it has (`wanted()` skips names the cache does not hold).
- **Check.** `GET /python/status` lists the packages of the environment; a run `python("import scipy, sympy, pypdf; print(scipy.__version__)")` proves it.
- **Rollback.** Remove lines from the yaml (and from `CODE_PYTHON_PACKAGES` if set) → next fill makes a new generation without them; the old generation stays until `--keep` prunes it, and `current` can be pointed back at it by hand.

### 694.5 Tests and what is verified

`code-runner/tests/test_toolchains_fill.py::test_shipped_python_wheels_are_unique_valid_and_cover_the_chat_python_tool`: the shipped yaml parses, no duplicate name (normalised), valid names, the four versions, every default `CODE_PYTHON_PACKAGES` entry is in the wheel list, the new ones are present. `brain-assist/tests/test_python_tool.py` golden updated. Run in Docker `python:3.12`. **Not verified here** (by design the fill was not run): an actual offline `pip install --no-index` of the whole set on 3.14 in the sandbox image, real sizes on disk, import time of scipy/sklearn inside the 1536m tmpfs-limited worker. Resolution and sizes come from pip's dry-run and PyPI metadata.
