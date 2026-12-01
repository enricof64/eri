# SPDX-License-Identifier: AGPL-3.0-only
"""Build README images from the owner's B-orb artwork (design/icons/options/svg).

- docs/img/logo-orb-{dark,light}.svg: the EriOrb v2 alone (no tile), cropped.
- docs/img/apps/{brain,chat,note,task}.svg: the B-orb dark launcher tiles with
  rounded corners, for the per-app row.
"""
import re, sys, pathlib
repo = pathlib.Path(sys.argv[1])
src = repo / "design/icons/options/svg"
out = repo / "docs/img"
(out / "apps").mkdir(parents=True, exist_ok=True)

def logo(variant):
    s = (src / f"B-orb-brain-{variant}.svg").read_text()
    s = re.sub(r'<rect width="1024" height="1024" fill="url\(#bg\)"\s*/?>(</rect>)?', "", s)
    s = re.sub(r'<radialGradient id="bg".*?</radialGradient>', "", s, flags=re.S)
    s = s.replace('r="470"', 'r="398"')  # glow fits the crop: no hard square edge
    s = s.replace('viewBox="0 0 1024 1024" width="1024" height="1024"',
                  'viewBox="112 112 800 800" width="800" height="800" role="img" aria-label="Second Brain"')
    (out / f"logo-orb-{variant}.svg").write_text(s)

def tile(app):
    s = (src / f"B-orb-{app}-dark.svg").read_text()
    s = s.replace('<rect width="1024" height="1024" fill="url(#bg)">',
                  '<rect width="1024" height="1024" rx="230" fill="url(#bg)">', 1)
    s = s.replace('<rect width="1024" height="1024" fill="url(#bg)"/>',
                  '<rect width="1024" height="1024" rx="230" fill="url(#bg)"/>', 1)
    assert 'rx="230"' in s, app
    # Everything after the tile is clipped to the rounded square.
    head, tail = s.split('rx="230" fill="url(#bg)">', 1) if 'rx="230" fill="url(#bg)">' in s else s.split('rx="230" fill="url(#bg)"/>', 1)
    closer = '</rect>' if tail.startswith('</rect>') else ''
    tail = tail[len(closer):]
    body, end = tail.rsplit('</svg>', 1)
    clip = '<clipPath id="tile"><rect width="1024" height="1024" rx="230"/></clipPath>'
    head = head.replace('<defs>', '<defs>' + clip, 1)
    s = head + 'rx="230" fill="url(#bg)">' + closer + '<g clip-path="url(#tile)">' + body + '</g></svg>' + end
    (out / "apps" / f"{app}.svg").write_text(s)

for v in ("dark", "light"):
    logo(v)
for a in ("brain", "chat", "note", "task"):
    tile(a)
print("ok")
