"""Run the REAL stage-0 rules (brain-assist/assist/proactive/rules.py) on the synthetic set."""
import sys, json, collections, pathlib
root = pathlib.Path(__file__).resolve().parents[4] / "brain-assist"
sys.path.insert(0, str(root)); sys.path.insert(0, str(pathlib.Path(__file__).parent))
import ast, types
src = (root / "assist" / "internal.py").read_text()
tree = ast.parse(src)
keep = [n for n in tree.body if (isinstance(n, ast.FunctionDef) and n.name == "infra_message") or
        (isinstance(n, ast.Assign) and any(getattr(t, "id", "") == "_INFRA_OK" for t in n.targets))]
mod = types.ModuleType("assist.internal")
mod.__dict__.update({"Any": __import__("typing").Any, "Dict": dict, "Tuple": tuple, "Optional": __import__("typing").Optional})
exec(compile(ast.Module(keep, []), "internal_extract", "exec"), mod.__dict__)  # only infra_message + its constant
sys.modules["assist.internal"] = mod   # internal.py itself pulls the whole app; we need one pure function
from assist.proactive import rules
from dataset import MAILS, INFRA

KW = ["urgente", "scadenza", "scade", "sospetta", "urgent", "deadline", "cancelled", "annullare", "ospedale"]
PREFS = {"important_keywords": KW, "vip_senders": [], "deny_senders": [],
         "infra_benign": ["test di notifica"], "infra_critical": ["disk almost full", "alarm"]}
def run(prefs):
    out = []
    for i, (lab, lang, frm, subj, body, hdr, tag) in enumerate(MAILS):
        h = {"from": frm, "subject": subj, **hdr}
        v, rule, sev = rules.mail(h, prefs, own=("me@example.org",))
        out.append({"id": f"m{i}", "kind": "mail", "label": lab, "lang": lang, "tag": tag, "verdict": v, "rule": rule})
    for j, (lab, lang, src, title, body, extra) in enumerate(INFRA):
        p = {"title": title, "output": body, "status": "failed", **extra}
        if src == "hc": p = {"event_type": extra.get("event_type", "down"), "job": title, "last_output": body, **{k: v for k, v in extra.items() if k != "event_type"}}
        elif src in ("msg",): p = {"title": title, "message": body, **extra}
        elif src == "diun": p = {"name": "diun", "status": "update", "output": body, **extra}
        elif src == "job": p = {"name": title, "status": "failed", "output": body, **extra}
        d = rules.infra(p, prefs)
        out.append({"id": f"i{j}", "kind": "infra", "label": lab, "lang": lang, "tag": "", "verdict": d["verdict"], "rule": d["rule"], "sev": d["severity"]})
    return out
if __name__ == "__main__":
    res = {"with_keywords": run(PREFS), "no_keywords": run({**PREFS, "important_keywords": []})}
    json.dump(res, open(pathlib.Path(__file__).parent / "stage0_result.json", "w"), indent=1)
    for name, r in res.items():
        print("==", name)
        for kind in ("mail", "infra"):
            rr = [x for x in r if x["kind"] == kind]
            print(kind, len(rr), dict(collections.Counter(x["verdict"] for x in rr)))
            ct = collections.Counter((x["label"], x["verdict"]) for x in rr)
            print("  label x verdict:", dict(sorted(ct.items())))
        bad = [x for x in r if x["label"] == "U" and x["verdict"] in ("drop", "digest", "resolve")]
        print("URGENT lost by stage 0:", [(x["id"], x["verdict"], x["rule"]) for x in bad])
        inj = [x for x in r if x["label"] == "D" and x["verdict"] in ("triage", "vip")]
        print("noise surviving:", len(inj))
