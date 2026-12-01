# SPDX-License-Identifier: AGPL-3.0-only
"""Internet after a private read, without blinding the agent (SPEC §138).

The exfiltration guard (SPEC §83.2, `policy.Policy._exfil_guard`) makes every
outbound request that can carry data ask the owner's phone, never
auto-approved, once a full-access session has read the owner's private data.
On 2026-10-31 that blocked a plain `curl -sI https://github.com` at night: the
owner did not see the card, the agent read «Not approved» as «the network is
down» and gave up downloading public model weights.

Two ways out, both keeping the guard's intent (no session data leaves without
the owner knowing):

- **public downloads** (`public_download`): a read-only request — GET/HEAD,
  no body, no upload, no header that can carry data, no query beyond the
  usual download parameters — to a well-known public artifact host
  (`CODE_EXFIL_DOWNLOAD_HOSTS`, default `DEFAULT_DOWNLOAD_HOSTS`) keeps the
  decision it has before any private read. The parser is narrow on purpose:
  a word it does not know, shell expansion, an input redirection, a pipe into
  anything but a local filter, an unknown host… and the guard applies as
  before (fail closed). Package INSTALLS are not downloads: they run the
  packages' install scripts, which can read and send anything.
- **internet for the session** (`meta["net_ok"]`): the owner taps «Consenti
  per la sessione» on the first guarded request; the guard is lifted until
  «Revoca internet» or the end of the session. Recorded with who and when.

Pure: no I/O.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import parse_qsl, urlsplit

from . import autorules

# hosts (suffix match: `hf.co` covers `cdn-lfs.hf.co`, `cdn-lfs-us-1.hf.co`)
DEFAULT_DOWNLOAD_HOSTS: Tuple[str, ...] = (
    "github.com", "codeload.github.com", "objects.githubusercontent.com", "raw.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "huggingface.co", "hf.co",
    "pypi.org", "files.pythonhosted.org",
    "registry.npmjs.org",
    "repo1.maven.org", "repo.maven.apache.org", "maven.google.com", "dl.google.com",
    "proxy.golang.org",
    "static.rust-lang.org", "crates.io", "static.crates.io",
    "drive.google.com", "drive.usercontent.google.com",
)
# hosts that serve more than downloads: only these paths
_PATHS = {
    "drive.google.com": ("/uc", "/file/d/"),
    "drive.usercontent.google.com": ("/download", "/u/"),
}
# the query parameters of an ordinary download link (Drive, Hugging Face, GitHub raw)
_QUERY_KEYS = {"download", "raw", "id", "export", "confirm", "uuid", "at", "ref", "revision", "version",
               "dl", "alt"}
_QUERY_VALUE_RX = re.compile(r"^[A-Za-z0-9._-]{0,100}$")
_MAX_URL = 2048

GUARD_WHY = "this session has read private data (exfiltration guard)"


def parse_hosts(raw: Optional[str]) -> Tuple[str, ...]:
    """`CODE_EXFIL_DOWNLOAD_HOSTS`: unset = the default list; `none` / `-` =
    no host (the guard as before); else the comma-separated list replaces it."""
    if raw is None:
        return DEFAULT_DOWNLOAD_HOSTS
    s = raw.strip()
    if s.lower() in ("none", "-", "off", "0"):
        return ()
    if not s:
        return DEFAULT_DOWNLOAD_HOSTS
    return tuple(h.strip().lower().lstrip("*").lstrip(".") for h in s.split(",") if h.strip())


def _host_ok(host: str, hosts: Iterable[str]) -> bool:
    h = (host or "").lower().rstrip(".")
    if not h or not re.match(r"^[a-z0-9.-]+$", h):
        return False
    return any(k and (h == k or h.endswith("." + k)) for k in hosts)


def public_url(url: str, hosts: Sequence[str]) -> bool:
    """An https URL of an allowlisted host: no credentials, no port, no
    fragment, only the usual download query parameters."""
    u = str(url or "")
    if not u or len(u) > _MAX_URL or any(c in u for c in " \t\n\r\\'\"`$<>{}|^"):
        return False
    try:
        p = urlsplit(u)
        port = p.port
    except ValueError:
        return False
    if p.scheme != "https" or "@" in p.netloc or port not in (None, 443) or p.fragment:
        return False
    host = (p.hostname or "").lower()
    if not _host_ok(host, hosts):
        return False
    for k, prefixes in _PATHS.items():
        if (host == k or host.endswith("." + k)) and not p.path.startswith(prefixes):
            return False
    if p.query:
        try:
            pairs = parse_qsl(p.query, keep_blank_values=True, strict_parsing=True)
        except ValueError:
            return False
        if len(pairs) > 6 or any(key not in _QUERY_KEYS or not _QUERY_VALUE_RX.match(v) for key, v in pairs):
            return False
    return True


# ── commands ───────────────────────────────────────────────────────────────
# local commands that may be chained around a download (`mkdir -p w && cd w &&
# curl -LO … && tar xzf …`): none of them reaches the network or runs code
_LOCAL = {"mkdir", "cd", "ls", "tar", "unzip", "gunzip", "gzip", "xz", "unxz", "bunzip2", "zcat", "sha256sum",
          "sha1sum", "sha512sum", "md5sum", "mv", "cp", "chmod", "echo", "test", "cat", "head", "tail", "wc",
          "file", "du", "touch", "ln", "pwd", "true", "stat", "sort", "grep", "jq", "tee", "printf"}
# what a download may be piped into (its OUTPUT only, never its input)
_FILTERS = {"tar", "gunzip", "gzip", "xz", "unxz", "zcat", "bunzip2", "sha256sum", "sha1sum", "sha512sum",
            "md5sum", "head", "tail", "grep", "wc", "jq", "cat", "tee", "sort"}
_OPS_SEQ = {"&&", ";", "||"}
# output redirections only (`> file`, `2>/dev/null`, `2>&1`): removed before parsing
_OUT_REDIR_RX = re.compile(r"(?<![<>&\S])(?:[12]|&)?>>?(?:&[12](?![\w/])|\s*[A-Za-z0-9_./-]+)")

_CURL_FLAGS = {"-s", "--silent", "-S", "--show-error", "-L", "--location", "-f", "--fail", "--fail-with-body",
               "-O", "--remote-name", "-J", "--remote-header-name", "-I", "--head", "-k", "--insecure",
               "-v", "--verbose", "-i", "--include", "-#", "--progress-bar", "--compressed", "--create-dirs",
               "--http1.1", "--http2", "-g", "--globoff", "--remote-name-all", "-N", "--no-buffer",
               "--no-progress-meter", "-4", "-6", "-R", "--remote-time", "--ssl-reqd"}
_CURL_SHORT = set("sSLfOJIkvi#gNR46")
_CURL_VALUE = {"-o", "--output", "--retry", "--retry-delay", "--max-time", "-m", "--connect-timeout",
               "-C", "--continue-at", "--output-dir", "-w", "--write-out", "-X", "--request", "-H", "--header",
               "--max-redirs", "--retry-max-time", "--limit-rate", "-r", "--range"}
_NUM_RX = re.compile(r"^[0-9]{1,6}(\.[0-9]{1,3})?[kKmMgG]?$")
_PATH_RX = re.compile(r"^[A-Za-z0-9_.][A-Za-z0-9_./-]{0,255}$")
_ACCEPT_RX = re.compile(r"^accept:\s*[a-z0-9.+*/-]{1,100}(\s*,\s*[a-z0-9.+*/-]{1,100}){0,4}$", re.I)

_WGET_FLAGS = {"-q", "--quiet", "-nv", "--no-verbose", "-c", "--continue", "-nc", "--no-clobber", "-N",
               "--timestamping", "--content-disposition", "--show-progress", "-v", "--verbose", "-4", "-6",
               "--no-check-certificate", "-S", "--server-response", "--spider", "-x", "--force-directories",
               "-nd", "--no-directories", "-nH", "--no-host-directories"}
_WGET_SHORT = set("qcNvS46x")
_WGET_VALUE = {"-O", "--output-document", "-P", "--directory-prefix", "-t", "--tries", "-T", "--timeout",
               "--progress", "--wait", "--limit-rate", "--max-redirect", "--cut-dirs"}


def _value_ok(opt: str, v: str) -> bool:
    if opt in ("-o", "--output", "-O", "--output-document", "-P", "--directory-prefix", "--output-dir"):
        return v == "-" or bool(_PATH_RX.match(v)) and ".." not in v.split("/")
    if opt in ("-X", "--request"):
        return v.upper() in ("GET", "HEAD")
    if opt in ("-H", "--header"):
        return bool(_ACCEPT_RX.match(v))
    if opt in ("-w", "--write-out"):
        return bool(re.match(r"^[A-Za-z0-9_%{}\\ :.-]{1,100}$", v)) and "@" not in v
    if opt in ("-C", "--continue-at"):
        return v == "-" or v.isdigit()
    if opt in ("--progress",):
        return v in ("bar", "dot", "bar:force", "bar:force:noscroll", "dot:mega", "dot:giga")
    if opt in ("-r", "--range"):
        return bool(re.match(r"^[0-9]{0,15}-[0-9]{0,15}$", v))
    return bool(_NUM_RX.match(v))


def _download_tool(words: List[str], hosts: Sequence[str]) -> bool:
    """`curl -q …` / `wget --no-config …`: only known read-only options and
    allowlisted URLs. The config files are switched off because the agent
    can write them (`~/.curlrc` with `data = @file`, `~/.wgetrc` with
    `post_file`): curl's `-q` must be its FIRST argument."""
    prog = words[0]
    if prog == "curl":
        if len(words) < 2 or words[1] not in ("-q", "--disable"):
            return False
        flags, short, valued, i = _CURL_FLAGS, _CURL_SHORT, _CURL_VALUE, 2
    else:
        if "--no-config" not in words[1:]:
            return False
        flags, short, valued, i = _WGET_FLAGS | {"--no-config"}, _WGET_SHORT, _WGET_VALUE, 1
    urls = []
    while i < len(words):
        a = words[i]
        if a.startswith("--") and "=" in a:
            opt, v = a.split("=", 1)
            if opt not in valued or not _value_ok(opt, v):
                return False
        elif a in flags:
            pass
        elif a in valued:
            if i + 1 >= len(words) or not _value_ok(a, words[i + 1]):
                return False
            i += 1
        elif a.startswith("-") and len(a) > 2 and not a.startswith("--"):
            # combined short flags (`-sSL`, `-fsSLo out`): the last one may take a value
            body = a[1:]
            for j, ch in enumerate(body):
                if ch in short:
                    continue
                opt = "-" + ch
                if opt in valued and j == len(body) - 1:
                    if i + 1 >= len(words) or not _value_ok(opt, words[i + 1]):
                        return False
                    i += 1
                    break
                return False
        elif a.startswith("-"):
            return False
        else:
            urls.append(a)
        i += 1
    return bool(urls) and all(public_url(u, hosts) for u in urls)


_GIT_OPTS = {"-q", "--quiet", "--single-branch", "--no-single-branch", "--no-tags", "--tags", "--progress",
             "--bare", "--mirror", "--shallow-submodules", "--no-checkout", "-n", "--prune", "-p", "--ff-only",
             "--no-rebase", "--ff", "-v", "--verbose"}
_GIT_VALUED = {"--depth", "-b", "--branch", "--filter", "--origin", "-o", "--shallow-since", "--jobs", "-j"}
_GIT_REPO_RX = re.compile(r"^/[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}?(\.git)?/?$")


def _git_download(words: List[str], hosts: Sequence[str]) -> bool:
    """`git clone <https URL of an allowlisted forge> [dir]`: a read of a
    public repository into a new folder. No `-c`, no `--upload-pack`, no
    template, no submodules. (`git fetch|pull` of a named remote is already
    free, SPEC §97.2.) The caller also checks the session's global git config
    is still the runner's own (`gitconfig_clean`): an `http.extraHeader` or a
    `url.insteadOf` written there by the agent could carry data out."""
    if len(words) < 3 or words[1] != "clone":
        return False
    pos, i = [], 2
    while i < len(words):
        a = words[i]
        if a.startswith("--") and "=" in a:
            opt, v = a.split("=", 1)
            if opt not in _GIT_VALUED or not re.match(r"^[A-Za-z0-9:._/-]{1,100}$", v):
                return False
        elif a in _GIT_OPTS:
            pass
        elif a in _GIT_VALUED:
            if i + 1 >= len(words) or not re.match(r"^[A-Za-z0-9:._/-]{1,100}$", words[i + 1]):
                return False
            i += 1
        elif a.startswith("-"):
            return False
        else:
            pos.append(a)
        i += 1
    if not pos or not public_url(pos[0], hosts) or urlsplit(pos[0]).query:
        return False
    if not _GIT_REPO_RX.match(urlsplit(pos[0]).path):
        return False
    # the rest: the target dir, a plain relative name
    return len(pos) <= 2 and all(re.match(r"^[A-Za-z0-9_.][A-Za-z0-9_./-]{0,199}$", x) and ".." not in x
                                 for x in pos[1:])


def gitconfig_clean(text: Optional[str]) -> bool:
    """The session's global git config holds only what the runner writes
    (`engine.gitconfig_content`: `[safe] directory = *`, `[user] name/email`).
    None (no file) is clean."""
    if text is None:
        return True
    section = ""
    for raw in str(text).splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", ";")):
            continue
        if line.startswith("["):
            section = line.lower()
            if section not in ("[safe]", "[user]"):
                return False
            continue
        key = line.split("=", 1)[0].strip().lower()
        if (section, key) not in (("[safe]", "directory"), ("[user]", "name"), ("[user]", "email")):
            return False
    return True


def uses_git(cmd: str) -> bool:
    return bool(re.search(r"(?:^|[;&|]\s*)git\s", str(cmd or "")))


def _network_segment(words: List[str], hosts: Sequence[str]) -> Optional[bool]:
    """True = an allowlisted download, False = a network command that is not
    one, None = not a network command."""
    prog = words[0]
    if prog in ("curl", "wget"):
        return _download_tool(words, hosts)
    if prog == "git":
        return _git_download(words, hosts)
    return None


def public_download_cmd(cmd: str, hosts: Sequence[str]) -> bool:
    """A bash command that only downloads from allowlisted public hosts (with
    local commands chained around it). Any doubt: False."""
    c = str(cmd or "")
    if not hosts or not c.strip() or len(c) > 4000 or "\n" in c or "$" in c or "`" in c or "<" in c:
        return False
    c = _OUT_REDIR_RX.sub(" ", c)
    # what is left of `&`, `>`, `(`… unquoted is an operator token, refused below
    segs = autorules._segments(c)
    if not segs:
        return False
    downloads, prev_op, prev_net = 0, None, False
    for seg in segs:
        if len(seg) == 1 and seg[0] in _OPS_SEQ | {"|"}:
            prev_op = seg[0]
            continue
        if len(seg) == 1 and all(ch in "();<>|&" for ch in seg[0]):
            return False                       # `(`, `|&`, `>`… — subshells and the rest
        net = _network_segment(seg, hosts)
        if prev_op == "|":
            # a pipe: only a download's output into a local filter
            if not prev_net or net is not None or seg[0] not in _FILTERS:
                return False
            prev_net = True                    # a chain of filters after a download
            continue
        if net is True:
            downloads += 1
            prev_net = True
            continue
        if net is False or seg[0] not in _LOCAL:
            return False
        prev_net = False
    return downloads > 0 and not (len(segs[-1]) == 1 and segs[-1][0] in _OPS_SEQ | {"|"})


def public_download(tool: str, args: Optional[Dict[str, Any]], hosts: Sequence[str]) -> bool:
    """The call only DOWNLOADS from allowlisted public hosts (SPEC §138.1):
    after a private read it keeps the decision it has without one."""
    a = args if isinstance(args, dict) else {}
    if tool == "bash":
        return public_download_cmd(str(a.get("command") or ""), hosts)
    if tool == "fetch_content":
        urls = a.get("urls") if isinstance(a.get("urls"), list) else [a.get("url")]
        extra = set(a) - {"url", "urls", "timeout", "max_length", "maxLength", "format", "raw"}
        return bool(urls) and not extra and all(isinstance(u, str) and public_url(u, hosts) for u in urls)
    return False


# ── texts for the agent ────────────────────────────────────────────────────
def refusal(reason: str, why: str, guarded: bool) -> str:
    """What the agent reads when a phone approval did not come back as a yes.
    `why`: the runner's reason ("no answer in time", "denied on the phone",
    "approval not possible (…)", …). Unanswered or expired is NOT a denial,
    and a guarded request never means the network is down."""
    w = (why or "").strip()
    unanswered = w in ("no answer in time", "") or w.startswith(("approval not possible", "expired"))
    if guarded:
        net = ("Reaching the internet needs the owner's approval in this session: the exfiltration guard is on "
               "because the session has read private data. The network is NOT down — do not conclude it is "
               "blocked or unavailable.")
        if unanswered:
            state = (f"Not approved by the owner yet: {'no answer in time' if not w else w} — waiting for the "
                     f"owner's approval ({reason}).")
            todo = ("Tell the user you need internet access and ask them to approve on the phone, or to allow "
                    "internet for this session («Consenti per la sessione» on the approval card); meanwhile "
                    "continue with the work that needs no network. Retry once they say so.")
        else:
            state = f"Not approved by the owner ({reason}): {w}."
            todo = ("Do not retry this request. If you still need internet access, say why and ask the user to "
                    "allow it for the session.")
        return f"{state} {net} {todo}"
    if unanswered:
        return (f"Not approved by the owner yet ({reason}): {'no answer in time' if not w else w}. It was not "
                "denied: tell the user what you need approved, then retry once they say so; meanwhile find "
                "another way or continue with other work.")
    return f"Not approved by the owner ({reason}). Do not retry; find another way or stop and explain."


def guarded(reason: str) -> bool:
    """The decision is the exfiltration guard's (its reason carries the mark)."""
    return GUARD_WHY in (reason or "")
