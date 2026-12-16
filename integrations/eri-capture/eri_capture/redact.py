# SPDX-License-Identifier: MPL-2.0
"""Secret and personal-data redaction, applied BEFORE anything is spooled or sent (SPEC §810.4).

The patterns mirror the repo's secret rules (gitleaks defaults) and the classes of the
privacy-guard (email, phone, IPv4, host paths). Replacement: `[redacted:<class>]`.
`_RULES` is the same list as `_REDACT` in eri-brain-api/brain_api/capture.py (a test keeps them equal).
"""
import re

_RULES = (
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")),
    ("url-credentials", re.compile(r"(?i)\b([a-z][a-z0-9+.-]{0,20}://)[^\s/:@]{1,100}:[^\s]{1,200}@")),
    ("auth-header", re.compile(r"(?i)\b(authorization[\"']?\s*[:=]\s*[\"']?)(?:basic|token|bearer|digest)\s+[^\s\"']{6,}")),
    ("api-key", re.compile(r"\b(?:sk|pk|rk)[-_][A-Za-z0-9_-]{20,}")),
    ("sendgrid-key", re.compile(r"\bSG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}")),
    ("telegram-token", re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{35}\b")),
    ("webhook-url", re.compile(r"https://(?:hooks\.slack\.com/services|discord(?:app)?\.com/api/webhooks)/[A-Za-z0-9/_-]{8,}")),
    ("anthropic-key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{8,}")),
    ("github-token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})")),
    ("gitlab-token", re.compile(r"\bglpat-[A-Za-z0-9_-]{8,}")),
    ("hf-token", re.compile(r"\bhf_[A-Za-z0-9]{8,}")),
    ("npm-token", re.compile(r"\bnpm_[A-Za-z0-9]{8,}")),
    ("slack-token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
    ("aws-key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("google-key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("brain-token", re.compile(r"\b(?:sbmcp|ecm1|ecs1)[_.][A-Za-z0-9._-]{16,}")),
    ("bearer", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{20,}")),
    ("query-secret", re.compile(r"(?i)([?&](?:[a-z0-9_.-]*(?:key|token|password|passwd|secret|sig|signature))=)[^&\s\"']+")),
    ("cli-password", re.compile(r"(?i)(\s(?:-p|--password|--passwd|--token|--api-key|--secret)(?:\s+|=))(?:\"[^\"\n]*\"|'[^'\n]*'|\S+)")),
    ("secret-assignment", re.compile(
        r"(?i)((?:password|passwd|secret|token|api[_-]?key|private[_-]?key|credential)[A-Za-z0-9_.-]{0,40})"
        r"([\"']?\s*[:=]\s*)(?:\"[^\"\n]+\"|'[^'\n]+'|[^\s\"',;]+)")),
    ("email", re.compile(r"(?<![\w.+-])[A-Za-z0-9][A-Za-z0-9._%+-]{0,63}@[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63}){0,8}\.[A-Za-z]{2,}\b")),
    ("phone", re.compile(r"(?<![\w.])\+\d[\d \t().-]{7,}\d")),
    ("ipv4", re.compile(r"(?<![\w.])(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?![\w.])")),
    ("host-path", re.compile(r"(?<![\w.-])/mnt/(?:user0?|cache|disk\d+|disks|remotes|addons)(?:/[^\s\"'`<>|;:,)\]}]*)?")),
)


#: Files whose content must never be recorded (only the tool name and the path stay).
SECRET_PATH = re.compile(r"(?i)(^|/)(\.env(\..*)?|.*\.(pem|key|p12|pfx|kdbx)|id_(rsa|ed25519|ecdsa|dsa)(\.pub)?|"
                         r"credentials(\..*)?|.*secrets?\.(json|ya?ml|toml|env)|\.netrc|\.npmrc|\.pypirc|auth\.json)$")

_FLAGGED = ("secret-assignment", "query-secret", "cli-password", "auth-header")
_BLOB = re.compile(r"(?<![\w.-])[A-Za-z0-9+/_=-]{32,}(?![\w/.-])")
_ENV_ASSIGN = re.compile(r"(?<![\w.-])([A-Z][A-Z0-9_]{2,}=)(?:\"[^\"\n]*\"|'[^'\n]*'|\S+)")


def redact(text: str) -> str:
    if not text:
        return ""
    for name, rx in _RULES:
        if name in _FLAGGED:
            text = rx.sub(lambda m, n=name: f"{m.group(1)}{m.group(2) if n == 'secret-assignment' else ''}[redacted:{n}]", text)
        elif name == "url-credentials":
            text = rx.sub(lambda m: f"{m.group(1)}[redacted:{name}]@", text)
        else:
            text = rx.sub(f"[redacted:{name}]", text)
    return text


def redact_command(cmd: str) -> str:
    """Shell commands are redacted harder: every ENV=value assignment and every long opaque blob goes."""
    t = redact(cmd or "")
    t = re.sub(r"(\s-p)([^\s=-]\S{2,})", r"\1[redacted:cli-password]", t)         # mysql -psecret
    t = _ENV_ASSIGN.sub(lambda m: f"{m.group(1)}[redacted:env]", t)
    return _BLOB.sub("[redacted:blob]", t)


def is_secret_path(path: str) -> bool:
    return bool(SECRET_PATH.search(path or ""))
