# SPDX-License-Identifier: MPL-2.0
"""Writes the small pack the TypeScript tests read (apps/eri-cli/core/test/fixtures/docs-pack). Run by hand when the format changes:

    python tests/gen_ts_fixture.py ../apps/eri-cli/core/test/fixtures/docs-pack

Three shards: `ours` (docs, Apache-2.0), `so-hot` (Q&A, CC BY-SA 4.0 and 3.0) and `swiftui-xcode` (local_only). Vectors come
from the trigram embedder of conftest.py, which the TypeScript test re-implements: same text, same vector, same ranking.
"""
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
from conftest import FakeEmbedder  # noqa: E402
from docs_index.shard import ShardWriter  # noqa: E402

DOCS = [
    ("coroutines.md#1", "Coroutines > Cancellation", "Cancelling a coroutine is cooperative. Call ensureActive() in loops.\n\n```kotlin\nwhile (isActive) {\n    doWork()\n}\n```"),
    ("coroutines.md#2", "Coroutines > Timeouts", "Use withTimeout to bound work; it throws TimeoutCancellationException."),
    ("ktor.md#1", "Ktor client > Timeout per request", "Set `timeout { requestTimeoutMillis = 5000 }` in the request builder."),
    ("gradle.md#1", "Gradle > Build cache", "The build cache stores task outputs so that identical tasks are not run twice."),
    ("tauri.md#1", "Tauri > Commands", "Expose a Rust function to the frontend with the #[tauri::command] attribute."),
]
QA = [
    ("so:100", "How to cancel a coroutine immediately", "Q: How to cancel a coroutine immediately\nHow do I stop a running job?\n\nA (accepted, +87):\nUse job.cancel() only cooperates if the loop calls ensureActive() or a suspending function.", 87, 1, 2021, "CC BY-SA 4.0", "Ann", 1),
    ("so:101", "Git worktree remove with a dirty tree", "Q: Git worktree remove with a dirty tree\nIt refuses.\n\nA (accepted, +40):\nUse git worktree remove --force path.\n\nA2 (+25):\nOr clean the tree first.", 40, 1, 2012, "CC BY-SA 3.0", "Bob", 1),
    ("so:102", "Docker compose depends_on healthcheck", "Q: Docker compose depends_on healthcheck\nWait for db.\n\nA (+12):\nUse condition: service_healthy under depends_on.", 12, 0, 2020, "CC BY-SA 4.0", "Cy", 0),
]


def main(out: Path) -> None:
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    fe = FakeEmbedder()
    w = ShardWriter(out, "ours")
    for uid, title, text in DOCS:
        w.add({"id": f"ours:kmp/{uid}", "doc": f"kmp/{uid.split('#')[0]}", "book": "kmp", "title": title, "kind": "ref", "text": text,
               "tags": "kmp", "licence": "Apache-2.0", "author": "", "url_path": f"https://example.test/docs/{uid.split('#')[0]}"}, fe.vec(title + "\n" + text))
    w.checkpoint("done")
    w.finalize({"family": "ours", "embedder": fe.name}, keep_prev=False)
    w = ShardWriter(out, "so-hot")
    for uid, title, text, score, acc, year, lic, author, hot in QA:
        w.add({"id": uid, "doc": uid, "book": "so", "title": title, "kind": "qa", "text": text, "tags": "kotlin git docker", "score": score,
               "accepted": acc, "year": year, "licence": lic, "author": author, "url_path": f"questions/{uid.split(':')[1]}", "hot": hot},
              fe.vec(title + "\n" + text))
    w.checkpoint("done")
    w.finalize({"family": "so", "embedder": fe.name, "tier": "hot"}, keep_prev=False)
    w = ShardWriter(out, "swiftui-xcode")
    w.add({"id": "swiftui-xcode:view#1", "doc": "view", "book": "swiftui", "title": "View", "kind": "ref", "text": "Synthetic entry of a shard that must stay on this machine.",
           "licence": "proprietary", "url_path": "x"}, None)
    w.checkpoint("done")
    w.finalize({"family": "swiftui-xcode", "embedder": None, "local_only": True}, keep_prev=False)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
