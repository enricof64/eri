# SPDX-License-Identifier: AGPL-3.0-only
"""In-memory double of ``project_faces.PgFaceStore`` (design 2026-12-05-business-projects).

It delegates documents and goals to the in-memory doc and ticket stores, and claims a
(project, face) run exactly like the SQL does: first claim wins, later ones are a no-op.
Fictional people and texts only."""
from __future__ import annotations

import itertools
from typing import Any, Dict, List, Mapping, Optional, Sequence


class MemoryFaceStore:
    def __init__(self, space_store, ticket_store, doc_store):
        self.sp, self.tickets, self.docs = space_store, ticket_store, doc_store
        self.faces_: Dict[str, List[str]] = {}
        self.runs_: Dict[tuple, Dict[str, Any]] = {}
        self._n = itertools.count(1)

    @staticmethod
    def _ulid(n: int) -> str:
        return format(n, "026d").replace("0", "A")[:26]

    def new_doc_id(self) -> str:
        return "pd_" + self._ulid(next(self._n))

    def new_goal_id(self) -> str:
        return "tg_" + self._ulid(next(self._n))

    def faces(self, pid: str) -> List[str]:
        return list(self.faces_.get(pid, []))

    def faces_many(self, pids: Sequence[str]) -> Dict[str, List[str]]:
        return {p: list(self.faces_[p]) for p in pids if p in self.faces_}

    def runs(self, pid: str) -> List[str]:
        return [f for (p, f) in self.runs_ if p == pid]

    def replace_faces(self, pid: str, faces: Sequence[str], actor: str) -> None:
        if faces:
            self.faces_[pid] = list(faces)
        else:
            self.faces_.pop(pid, None)

    def apply_face(self, pid: str, face: str, actor: str, docs: Sequence[Mapping[str, Any]],
                   goals: Sequence[Mapping[str, Any]], goal_cap: int) -> Optional[Dict[str, List[str]]]:
        if (pid, face) in self.runs_:
            return None
        made: Dict[str, List[str]] = {"docs": [], "goals": []}
        self.runs_[(pid, face)] = {"applied_by": actor, "created": made}
        for d in docs:
            self.docs.create_doc({"id": d["id"], "project_id": pid, "kind": "doc", "title": d["title"],
                                  "body": d["body"], "status": "draft", "supersedes": None,
                                  "author": actor})
            made["docs"].append(d["id"])
        room = max(0, goal_cap - self.tickets.goal_count_active(pid))
        for g in goals[:room]:
            self.tickets.create_goal({"id": g["id"], "project_id": pid, "title": g["title"],
                                      "description": "", "target_date": None, "status": "active"},
                                     {"actor": actor})
            made["goals"].append(g["id"])
        return made

    def drop_project(self, pid: str) -> None:
        """What ON DELETE CASCADE does."""
        self.faces_.pop(pid, None)
        for k in [k for k in self.runs_ if k[0] == pid]:
            self.runs_.pop(k)
