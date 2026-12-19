# SPDX-License-Identifier: MPL-2.0
"""The `internal` task provider (SPEC §989) beyond the shared contract: it keeps its data, keeps people apart, never makes a twin
of a retried create, and refuses sharing in plain words. No network."""
import asyncio

import pytest

from assist.errors import ApiError
from assist.tasks import internal_store as st
from assist.tasks.backend import ConflictError
from assist.tasks.model import Task


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def path(tmp_path):
    st.reset()
    p = str(tmp_path / "t.sqlite")
    yield p
    st.reset()


def test_a_first_look_creates_one_inbox_and_the_tasks_survive_a_restart(path):
    a = st.InternalTasks("alice", path)
    [inbox] = run(a.lists())
    assert inbox.name == "Inbox" and len(run(a.lists())) == 1
    t = run(a.create(inbox.id, Task(id="", list_id=inbox.id, title="Pane", labels=["spesa"], priority=2)))
    st.reset()                                           # the process restarts
    b = st.InternalTasks("alice", path)
    got = run(b.tasks(inbox.id))
    assert [(x.title, x.labels, x.priority, x.etag) for x in got] == [("Pane", ["spesa"], 2, t.etag)]


def test_people_are_kept_apart(path):
    a, b = st.InternalTasks("alice", path), st.InternalTasks("bob", path)
    la = run(a.lists())[0]
    t = run(a.create(la.id, Task(id="", list_id=la.id, title="Mio")))
    lb = run(b.lists())[0]
    assert run(b.tasks(lb.id)) == []
    for call in (lambda: b.tasks(la.id), lambda: b.get(la.id, t.id)):
        with pytest.raises(ApiError) as e:
            run(call())
        assert e.value.status_code == 404
    run(b.delete(la.id, t.id))                           # somebody else's task: nothing happens
    assert len(run(a.tasks(la.id))) == 1


def test_a_retried_create_with_the_same_uid_is_the_same_task_and_a_stale_etag_conflicts(path):
    a = st.InternalTasks("alice", path)
    lid = run(a.lists())[0].id
    one = run(a.create(lid, Task(id="", list_id=lid, title="Una", uid="phone-made-uid-1")))
    two = run(a.create(lid, Task(id="", list_id=lid, title="Una", uid="phone-made-uid-1")))
    assert one.id == two.id and len(run(a.tasks(lid))) == 1
    new = run(a.update(lid, one.id, {"title": "Due"}, one.etag))
    assert new.etag != one.etag
    with pytest.raises(ConflictError) as e:
        run(a.update(lid, one.id, {"title": "Tre"}, one.etag))
    assert e.value.current.title == "Due"


def test_sharing_says_what_it_is_and_the_flags_are_off(path):
    a = st.InternalTasks("alice", path)
    assert a.capabilities.sharing is False and a.capabilities.attribution is False
    lid = run(a.lists())[0].id
    assert run(a.shares(lid)) == []
    with pytest.raises(ApiError) as e:
        run(a.share(lid, "bob", True))
    assert e.value.status_code == 501 and "built-in task store" in e.value.message


def test_deleting_a_list_takes_its_tasks_and_a_new_list_is_empty(path):
    a = st.InternalTasks("alice", path)
    first = run(a.lists())[0]
    other = run(a.create_list("Casa", "#ff0000"))
    run(a.create(other.id, Task(id="", list_id=other.id, title="x")))
    run(a.delete_list(other.id))
    assert [tl.id for tl in run(a.lists())] == [first.id]
    with pytest.raises(ApiError):
        run(a.tasks(other.id))


def test_an_erasure_removes_a_persons_tasks_and_only_theirs(path, monkeypatch):
    """The store keys its rows by `user_id`, the column `assist.erase` looks for: forgetting a person forgets their tasks."""
    import os
    from assist import erase
    monkeypatch.setenv("DATA_DIR", os.path.dirname(path))
    monkeypatch.setenv("ERI_RAW_DIR", "/nonexistent")
    a, b = st.InternalTasks("alice", path), st.InternalTasks("bob", path)
    la, lb = run(a.lists())[0], run(b.lists())[0]
    run(a.create(la.id, Task(id="", list_id=la.id, title="Mia")))
    run(b.create(lb.id, Task(id="", list_id=lb.id, title="Sua")))
    erase.erase(["alice"], dry_run=False)
    c = st.db(path).conn()
    assert c.execute("SELECT COUNT(*) FROM tasks WHERE user_id='alice'").fetchone()[0] == 0
    assert c.execute("SELECT COUNT(*) FROM task_lists WHERE user_id='alice'").fetchone()[0] == 0
    assert c.execute("SELECT COUNT(*) FROM tasks WHERE user_id='bob'").fetchone()[0] == 1
