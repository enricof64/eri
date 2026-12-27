#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Materialise the golden dataset (shared/mail-golden/dataset.json, invented, example.test only) into REAL per-mailbox
stores written by the Python oracle, plus `mailboxes.json` (the person -> mailbox chips the Rust service reads) and a key file.
The Rust golden test opens the result READ-ONLY. Run from brain-assist/:
    python3 ../rust/crates/eri-mail-core/tests/materialise.py <out dir>
Rust-side loading (the writer, with ckey grouping) is the next slice."""
import json
import os
import sys
import time
from pathlib import Path

sys.path[:0] = [os.getcwd(), os.path.join(os.getcwd(), "tests"), os.path.join(os.getcwd(), "..", "packages")]
from _mailworld import World, env_  # noqa: E402

NOW = 1796169600


class MP:
    def setenv(self, k, v):
        os.environ[k] = v

    def setattr(self, obj, name, val):
        setattr(obj, name, val)


def main() -> None:
    out = Path(sys.argv[1]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    ds = json.load(open(Path(__file__).resolve().parents[4] / "shared" / "mail-golden" / "dataset.json"))
    time.time = lambda: float(NOW)
    w = World(MP(), out, {p: [(m, ds["own"][m]) for m in mbs] for p, mbs in ds["persons"].items()})
    for m in ds["messages"]:
        e = env_(m["id"], minutes=m["minutes"], subject=m["subject"], snippet=m.get("snippet", ""), seen=m.get("seen", True),
                 flagged=m.get("flagged", False), frm=m["from"], to=tuple(m.get("to", ["owner@example.test"])),
                 containers=tuple(m.get("containers", ["INBOX"])), irt=m.get("in_reply_to", ""), refs=m.get("references", []),
                 att=m.get("att", False), list_id=m.get("list_id", ""))
        w.st(m["person"], m["mailbox"]).upsert(e, tuple(m["verdict"]) if m.get("verdict") else None)
    modes = ds.get("modes", {})            # the asked mode of a mailbox (`live` is listed, never read); absent = `index`
    boxes = {p: [{"id": b.id, "label": b.label, "address": b.address, "provider": b.provider, **({"mode": modes[b.id]} if b.id in modes else {})}
                 for b in bs] for p, bs in w.boxes.items()}
    w.close()
    json.dump({"persons": boxes}, open(out / "mailboxes.json", "w"), indent=1)
    print("ok", out)


if __name__ == "__main__":
    main()
