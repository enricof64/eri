# SPDX-License-Identifier: AGPL-3.0-only
"""File conversion (SPEC §81): `convert_file` turns an attached file or an
artifact into a PDF the person downloads from the chat.

- `engine.py` the converter client (Gotenberg: Chromium for HTML/Markdown/
  text/images, LibreOffice for office documents), off unless `CONVERT_URL`
- `tool.py`   the `convert_file` server tool

The model never retypes the file: the tool reads the original bytes (the
attachment, kept in memory for `ATTACH_TTL_S`) or the stored artifact.
"""
