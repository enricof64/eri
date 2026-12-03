# SPDX-License-Identifier: AGPL-3.0-only
"""ERI Code (SPEC §25): `/v1/code/*`, the bridge to code-runner."""
from .routes import router  # noqa: F401
from . import service  # noqa: F401
from . import forges  # noqa: F401
from . import repo_inventory  # noqa: F401
from . import github_app  # noqa: F401
from . import github_users  # noqa: F401
from . import forks  # noqa: F401
from . import local_llm  # noqa: F401
from . import cli_remote, cli_sync  # noqa: F401
from . import cli_brain  # noqa: F401
from . import cli_secret  # noqa: F401
from . import cli_capture  # noqa: F401
from . import cli_work  # noqa: F401
from . import project_catalog  # noqa: F401
from . import new_project  # noqa: F401
from . import project_artifacts  # noqa: F401
from . import browse  # noqa: F401
from . import scheduled  # noqa: F401
