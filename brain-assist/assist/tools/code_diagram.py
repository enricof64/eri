# SPDX-License-Identifier: MPL-2.0
"""project_diagram / project_diagrams: Archify diagrams of a work project
(SPEC §181.17, P4).

`project_diagram` queues ONE source-backed diagram that answers a question
about a project's code («disegnami il flusso di login»): an `archify` job of
the maps queue, the same route as the Mappe tab's «Nuovo diagramma»
(`code_maps.draw`: code permission, the person's own client, the project's
model choice and budgets). It returns at once; the diagram shows up in the
tab when the job ends (5–15 minutes on the local model).

`project_diagrams` lists a project's diagrams or reads one as compact
structured text from its JSON IR (never the HTML), so ERI can answer from
it. The IR is model-written text from repository content: external data
(SPEC §39), wrapped as untrusted.

Offered like `code_architecture`: in a work space where the person may use
ERI Code, for the chat clients, after every other tool.
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from ..tool_core import ServerTool, ToolContext, clip, register, report

DRAW = "project_diagram"
LIST = "project_diagrams"
TYPES = ("architecture", "workflow", "sequence", "dataflow", "lifecycle", "erd", "class", "tree", "timeline",
         "waterfall")
# layout and styling of the IR: nothing a reader needs to understand the diagram
_LAYOUT = {"x", "y", "w", "h", "width", "height", "row", "col", "routing", "route", "waypoints", "bends",
           "animation", "visual_preset", "quality_profile", "output", "icon", "color", "style", "layout",
           "position", "size", "anchor", "ports", "span", "schema_version"}

DRAW_DESCRIPTION = (
    "Draw a NEW source-backed diagram of a code project with Archify, when the user asks to draw/visualize "
    "how something in a project works: «disegnami il flusso di login di X», «show the sequence of a voice "
    "turn». One diagram per call; it runs on the server and takes 5–15 minutes, then appears in the project's "
    "Mappe tab. Check project_diagrams first: an existing diagram may already answer. Returns at once."
)
DRAW_PARAMETERS: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "project": {"type": "string", "description": "project name or slug"},
        "question": {"type": "string", "description": "what the diagram must show, in the user's words"},
        "type": {"type": "string", "enum": list(TYPES),
                 "description": "diagram type; omit to let Archify choose"},
    },
    "required": ["project", "question"],
}
LIST_DESCRIPTION = (
    "List a code project's Archify diagrams, or read one (slug) as compact text from its structure (parts, "
    "steps, relationships, source evidence) to answer questions about how the project works."
)
LIST_PARAMETERS: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "project": {"type": "string", "description": "project name or slug"},
        "slug": {"type": "string", "description": "a diagram's slug from the list, to read it"},
    },
    "required": ["project"],
}


def offer(p: Any, allowed_tools: Any) -> List[str]:
    """Both tools in a work space where the person may use ERI Code, for the
    chat clients (no closed channel profile); [] otherwise."""
    sp = getattr(p, "space", None)
    if sp is None or allowed_tools is not None or not getattr(sp, "code", False):
        return []
    if not str(getattr(sp, "id", "") or "").startswith("ws_"):
        return []
    return [DRAW, LIST]


async def _project(ctx: ToolContext, name: str) -> Any:
    """The project row (work.describe) or an error text for the model."""
    from ..code import work
    try:
        rows = await work.projects(ctx.principal)
    except Exception:  # noqa: BLE001
        return "Could not list the projects of this space."
    want = str(name or "").strip().lower()
    if not want:
        return "Please name the project."
    keys = ("name", "slug")
    exact = [r for r in rows if any(str(r.get(k) or "").lower() == want for k in keys)]
    if exact:
        return exact[0]
    sub = [r for r in rows if any(want in str(r.get(k) or "").lower() for k in keys)]
    if len(sub) == 1:
        return sub[0]
    names = ", ".join(str(r.get("name") or r.get("slug") or "") for r in rows[:20])
    return f"{'Ambiguous project name' if sub else 'Project not found'}. Projects with code: {names}"


async def _draw(ctx: ToolContext, args: Dict[str, Any]) -> str:
    from .. import code_maps
    from ..errors import ApiError
    sp = getattr(ctx.principal, "space", None)
    if sp is None:
        report(source="code_maps", err="not_allowed")
        return "Diagrams are available in a work space where you can use ERI Code."
    pr = await _project(ctx, args.get("project") or "")
    if isinstance(pr, str):
        report(source="code_maps", err="project")
        return pr
    dtype = str(args.get("type") or "").strip().lower()
    body = code_maps.DiagramIn(question=str(args.get("question") or ""), type=dtype if dtype in TYPES else None)
    try:
        d = await code_maps.draw(ctx.principal, sp.id, pr["id"], body)
    except ApiError as e:
        report(source="code_maps", err=e.code)
        return f"The diagram was not queued ({e.code}): {e.message}"
    job, run = d.get("job") or {}, d.get("run") or {}
    where = "the cloud model" if run.get("cloud") else "the local model"
    lines = [f"Queued an Archify diagram of {pr.get('name') or pr.get('slug')} on {where}"
             f" (position {job.get('position') or 1}). It takes about 5–15 minutes and will appear in "
             "Lavoro → the project → Mappe; tell the user, do not wait for it."]
    if run.get("cloud_fallback"):
        lines.append(f"(A cloud run was not possible: {run['cloud_fallback']}; it runs locally.)")
    report(source="code_maps", results=1)
    return "\n".join(lines)


def _compact(v: Any, depth: int = 0) -> Any:
    """The IR without layout and styling: what a reader needs."""
    if depth > 8:
        return None
    if isinstance(v, dict):
        out = {k: _compact(x, depth + 1) for k, x in v.items() if k not in _LAYOUT}
        return {k: x for k, x in out.items() if x not in (None, "", [], {})}
    if isinstance(v, list):
        return [x for x in (_compact(x, depth + 1) for x in v[:80]) if x not in (None, "", [], {})]
    return v


def ir_text(ir: Optional[Dict[str, Any]], limit: int = 3200) -> str:
    return clip(json.dumps(_compact(ir or {}), ensure_ascii=False, separators=(",", ":")), limit)


async def _list(ctx: ToolContext, args: Dict[str, Any]) -> str:
    from .. import code_maps
    from ..code import service as svc
    from ..errors import ApiError
    from ..untrusted import wrap_untrusted
    sp = getattr(ctx.principal, "space", None)
    if sp is None:
        report(source="code_maps", err="not_allowed")
        return "Diagrams are available in a work space where you can use ERI Code."
    pr = await _project(ctx, args.get("project") or "")
    if isinstance(pr, str):
        report(source="code_maps", err="project")
        return pr
    slug = str(args.get("slug") or "").strip()
    try:
        if slug:
            d = await code_maps.diagram_data(sp.id, pr["id"], code_maps._slug(slug))
            m = d.get("meta") or {}
            head = (f"Diagram «{m.get('title') or slug}» ({m.get('type')}) of {pr.get('name')}, commit "
                    f"{str(m.get('commit') or '')[:7]}, asked: {m.get('question') or ''}\n"
                    f"Cite it as archify:{slug}. Its structure:")
            report(source="code_maps", results=1)
            return head + "\n" + wrap_untrusted(f"archify diagram {slug}", ir_text(d.get("ir")))
        st = await svc.runner("GET", f"/maps/{sp.id}/{pr['id']}")
    except ApiError as e:
        report(source="code_maps", err=e.code)
        return f"Could not read the diagrams ({e.code})."
    rows = [code_maps.public_diagram(m) for m in st.get("diagrams") or [] if isinstance(m, dict)]
    job = st.get("archify_status") or {}
    lines = []
    if job.get("state") in ("queued", "waiting", "running"):
        lines.append(f"A diagram is being drawn now: «{job.get('question') or ''}» ({job.get('state')}).")
    if not rows:
        lines.append(f"{pr.get('name')} has no diagrams yet (project_diagram draws one).")
    else:
        lines.append("| slug | title | type | commit | date |\n|---|---|---|---|---|")
        lines += [f"| {m.get('slug')} | {m.get('title') or ''} | {m.get('type') or ''} | "
                  f"{str(m.get('commit') or '')[:7]} | {str(m.get('generated_at') or '')[:10]} |" for m in rows[:30]]
    report(source="code_maps", results=len(rows))
    return clip("\n".join(lines), 3800)


register(ServerTool(
    name=DRAW,
    description=DRAW_DESCRIPTION,
    parameters=DRAW_PARAMETERS,
    handler=_draw,
    timeout_s=30,
    source="code_maps",
    ability="project diagrams",
    idempotency="natural"))
register(ServerTool(
    name=LIST,
    description=LIST_DESCRIPTION,
    parameters=LIST_PARAMETERS,
    handler=_list,
    timeout_s=30,
    source="code_maps",
    ability="project diagrams",
    idempotency="natural"))
