# SPDX-License-Identifier: MPL-2.0
"""Video-call links (docs/operate/video-calls.md): a person creates a call, the app gives them a link, a guest opens it.

Media runs on a separate LiveKit server (an external, pinned service: `docker-compose.video.yml`); this package is only the
glue: the host API (`routes.py`), the PUBLIC guest page and join API under `/c/` (`public.py`), the tokens (`tokens.py`),
the store (`store.py`) and the thin LiveKit admin client (`livekit.py`). Everything answers 404 until `VIDEO_CALLS_ENABLED`.
"""
