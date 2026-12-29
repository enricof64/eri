# SPDX-License-Identifier: MPL-2.0
"""Himalaya FINTO per i test (lanciato come processo vero da assist/himalaya.py).

Legge la casella da `$MAIL_FAKE_DIR/mailbox.json`:
  {"<account>": {"<folder>": [{"id", "flags", "subject", "from": {"name","addr"},
                               "date", "has_attachment", "headers": {...}, "body"}]}}
Scrive ogni chiamata in `calls.jsonl` (argv + stdin) e gli invii in `sent.jsonl`.
Un `message read` SENZA `--preview` aggiunge il flag Seen (come il vero): i
test controllano che non succeda mai.
"""
import json
import os
import sys

D = os.environ["MAIL_FAKE_DIR"]


def main() -> int:
    argv = sys.argv[1:]
    stdin = "" if sys.stdin.isatty() else sys.stdin.read()
    with open(os.path.join(D, "calls.jsonl"), "a", encoding="utf-8") as f:
        # nomi (mai valori) delle variabili di posta viste dal processo
        env = sorted(k for k in os.environ if "MAIL" in k and k != "MAIL_FAKE_DIR")
        f.write(json.dumps({"argv": argv, "stdin": stdin, "env": env}) + "\n")
    with open(os.path.join(D, "mailbox.json"), encoding="utf-8") as f:
        box = json.load(f)
    # opzioni globali
    rest, i = [], 0
    while i < len(argv):
        a = argv[i]
        if a in ("--config", "--output"):
            i += 2
            continue
        if a == "--quiet":
            i += 1
            continue
        rest.append(a)
        i += 1
    opts, pos, i = {}, [], 2
    headers = []
    while i < len(rest):
        a = rest[i]
        if a in ("--account", "--folder", "--page-size", "--destination"):
            opts[a] = rest[i + 1]
            i += 2
            continue
        if a == "--header":
            headers.append(rest[i + 1])
            i += 2
            continue
        if a.startswith("--"):
            opts[a] = True
            i += 1
            continue
        pos.append(a)
        i += 1
    acc = opts.get("--account", "example")
    if acc not in box:
        sys.stderr.write(f"Error: cannot find account {acc}\n")
        return 1
    if os.environ.get("MAIL_FAKE_FAIL_ACCOUNT") == acc:
        sys.stderr.write("Error: cannot authenticate to IMAP server\nCaused by: credenziale SEGRETO rifiutata\n"
                         "Error: cannot authenticate to IMAP server\n")
        return 1
    folder = box[acc].get(opts.get("--folder", "INBOX"), [])
    cmd = tuple(rest[:2])
    if cmd == ("envelope", "list"):
        n = int(opts.get("--page-size", 10))
        out = [{k: m.get(k) for k in ("id", "flags", "subject", "from", "date", "has_attachment")}
               for m in folder][:n]
        print(json.dumps(out))
        return 0
    if cmd == ("message", "read"):
        m = next((x for x in folder if str(x["id"]) == pos[-1]), None)
        if m is None:
            sys.stderr.write("Error: cannot find message\n")
            return 1
        if "--preview" not in opts:
            m.setdefault("flags", []).append("Seen")
            with open(os.path.join(D, "mailbox.json"), "w", encoding="utf-8") as f:
                json.dump(box, f)
        hs = m.get("headers") or {}
        lines = [f"{h}: {hs[h]}" for h in headers if h in hs]
        print(json.dumps("\n".join(lines) + "\n\n" + (m.get("body") or "")))
        return 0
    if cmd == ("message", "export"):
        m = next((x for x in folder if str(x["id"]) == pos[-1]), None)
        if m is None or "raw" not in m or not isinstance(opts.get("--destination"), str):
            sys.stderr.write("Error: cannot export message\n")
            return 1
        with open(opts["--destination"], "w", encoding="utf-8") as f:
            f.write(m["raw"])
        return 0
    if cmd == ("message", "send"):
        if os.environ.get("MAIL_FAKE_SEND_FAIL"):
            sys.stderr.write("Error: cannot send message via SMTP\n")
            return 1
        if os.environ.get("MAIL_FAKE_COPY_FAIL"):          # consegnata, poi copia fallita
            with open(os.path.join(D, "sent.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps({"account": acc, "raw": stdin}) + "\n")
            sys.stderr.write("Error: cannot add IMAP message\nError: cannot add message to folder Sent\n")
            return 1
        with open(os.path.join(D, "sent.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"account": acc, "raw": stdin}) + "\n")
        return 0
    sys.stderr.write(f"fake: comando non previsto {cmd}\n")
    return 2


if __name__ == "__main__":
    sys.exit(main())
