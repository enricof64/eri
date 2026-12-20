# SPDX-License-Identifier: MPL-2.0
"""ERI's file layer: one interface (`FileStore`), one adapter per provider. See `base.py`."""
from .base import (AccessDenied, BadResponse, Capabilities, Entry, Exists, FileStore, NoSpace, NotFound, StoreError,
                   TooLarge, Unavailable, Unsupported, norm_path, split_path, variant)
from .eri_files import ERIFilesStore
from .factory import GUARD_KIND, PROVIDERS, make_store
from .local import LocalDirStore
from .nextcloud import NextcloudStore
from .util import fold
from .webdav import FLAVORS, WebDavStore

__all__ = ["AccessDenied", "BadResponse", "Capabilities", "Entry", "Exists", "FileStore", "NoSpace", "NotFound",
           "StoreError", "TooLarge", "Unavailable", "Unsupported", "norm_path", "split_path", "variant", "fold",
           "make_store", "PROVIDERS", "GUARD_KIND", "LocalDirStore", "NextcloudStore", "WebDavStore", "ERIFilesStore", "FLAVORS"]
