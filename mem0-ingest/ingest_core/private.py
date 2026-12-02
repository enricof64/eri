# SPDX-License-Identifier: AGPL-3.0-only
"""Files and folders of the Markdown mirror are NOT world-readable.

The mirror holds the full text of every ingested document (medical reports, payslips,
contracts) of every user, so a bare `open(path, "w")` under the container umask (0022 ->
files 0644, dirs 0755) hands it to any local account that can reach the bind mount
(`/mnt/user/appdata/second-brain/markdown` on the host, a Samba/NFS share, a backup job
running as another uid). Files are created 0640 and folders 0750: owner read/write,
GROUP read, nobody else.

Group-read and not 0600/0700 because the host operator's backup and the other containers
that may one day mount the volume read-only run as a different uid but can be given the
same group; today only `mem0-ingest` mounts it (docker-compose.yml, `markdown:` volume).
The mount root itself belongs to the host and is never touched. Files written by older
versions keep their 0644 until their document is rewritten: to tighten them all at once,
see docs/deploy (`chmod -R o-rwx <markdown dir>`).
"""

import os

FILE_MODE = 0o640
DIR_MODE = 0o750


def makedirs_private(path: str, root: str) -> None:
    """`os.makedirs(path)` where every folder CREATED below `root` gets DIR_MODE.

    Folders that already exist (including `root`, owned by the host) are left alone.
    """
    path, root = os.path.abspath(path), os.path.abspath(root)
    if not os.path.isdir(root):
        os.makedirs(root, mode=DIR_MODE, exist_ok=True)
        os.chmod(root, DIR_MODE)
    if os.path.commonpath([path, root]) != root:
        os.makedirs(path, mode=DIR_MODE, exist_ok=True)
        return
    rel = os.path.relpath(path, root)
    cur = root
    for part in ([] if rel == "." else rel.split(os.sep)):
        cur = os.path.join(cur, part)
        if not os.path.isdir(cur):
            os.makedirs(cur, mode=DIR_MODE, exist_ok=True)
            os.chmod(cur, DIR_MODE)          # mkdir mode is masked by the umask


def open_private(path: str, mode: str = "w", **kw):
    """`open(path, mode)` that creates the file 0640 and re-asserts it on rewrite."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, FILE_MODE)
    try:
        os.fchmod(fd, FILE_MODE)
        return os.fdopen(fd, mode, **kw)
    except BaseException:
        os.close(fd)
        raise
