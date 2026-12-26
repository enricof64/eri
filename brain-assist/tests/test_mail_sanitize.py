# SPDX-License-Identifier: MPL-2.0
"""ERI Mail HTML sanitiser (SPEC §941.6.3, slice-1 acceptance 5): a corpus of hostile HTML, none of which may survive."""
import re

import pytest

from assist.mailclient import sanitize as Z

HOSTILE = {
    "script": "<p>a</p><script>alert(1)</script>",
    "script_split": "<scr<script>ipt>alert(1)</scr</script>ipt>",
    "handler": '<p onclick="alert(1)" onmouseover=alert(2)>x</p>',
    "img_onerror": '<img src=x onerror="alert(1)">',
    "js_href": '<a href="javascript:alert(1)">x</a>',
    "js_href_entity": '<a href="java&#x73;cript:alert(1)">x</a>',
    "data_href": '<a href="data:text/html;base64,PHNjcmlwdD4=">x</a>',
    "remote_img": '<img src="http://tracker.example.com/p.gif" width=1 height=1>',
    "remote_img_https": '<img src="https://tracker.example.com/p.gif">',
    "srcset": '<img srcset="http://t.example.com/a.png 1x" src="cid:nothere">',
    "css_url": '<div style="background:url(http://t.example.com/x.png)">t</div>',
    "css_url_escaped": '<div style="background:u\\72l(http://t.example.com/x.png)">t</div>',
    "css_import": "<style>@import url(http://t.example.com/a.css);</style><p>s</p>",
    "css_expression": '<div style="width:expression(alert(1))">t</div>',
    "style_block_url": "<style>p{background:url(http://t.example.com/a.png)}</style><p>s</p>",
    "svg": '<svg onload="alert(1)"><image href="http://t.example.com/x"/></svg>s',
    "math": '<math><mi xlink:href="javascript:alert(1)">x</mi></math>',
    "meta_refresh": '<meta http-equiv="refresh" content="0;url=http://evil.example.com"><p>m</p>',
    "link": '<link rel="stylesheet" href="http://t.example.com/a.css"><p>l</p>',
    "base": '<base href="http://evil.example.com/"><p>b</p>',
    "iframe_nested": '<iframe src="http://evil.example.com"><iframe src="javascript:alert(1)"></iframe></iframe>after',
    "object": '<object data="http://evil.example.com/x.swf"></object><embed src="http://evil.example.com/x.swf">',
    "form": '<form action="http://evil.example.com"><input name=a value=b><button>go</button></form>',
    "body_background": '<body background="http://t.example.com/bg.png" onload="alert(1)">b</body>',
    "video": '<video src="http://t.example.com/v.mp4" poster="http://t.example.com/p.png"></video>',
    "comment_cdata": "<!--[if mso]><img src=http://t.example.com/x><![endif]--><![CDATA[<script>alert(1)</script>]]>",
    "unclosed": '<img src="http://t.example.com/x.png" alt="',
}
NEEDLES = re.compile(r"<script|<iframe|<object|<embed|<svg|<math|<meta|<link|<base|<form|<input|<style|<video|onerror|onclick|"
                     r"onload|onmouse|javascript:|vbscript:|http://|https://|url\(|@import|expression|srcset|background=|"
                     r"href=|<a[ >]", re.I)


@pytest.mark.parametrize("name", sorted(HOSTILE))
def test_nothing_hostile_survives(name):
    out, _ = Z.sanitize(HOSTILE[name])
    assert not NEEDLES.search(out), (name, out)


def test_the_document_carries_its_own_csp_and_is_data_only():
    d = Z.document(HOSTILE["remote_img"] + "<p>hello</p>")
    import html
    assert "default-src 'none'" in html.unescape(d["html"]) and "img-src data:" in d["html"] and d["csp"] == Z.CSP
    assert d["images_blocked"] == 1 and "[image not loaded]" in d["html"] and "hello" in d["html"]
    assert not re.search(r"https?://", d["html"].replace("http-equiv", ""))


def test_a_cid_image_is_inlined_from_the_message_only():
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 40
    out, blocked = Z.sanitize('<img src="cid:logo@example.com" alt="Logo"><img src="cid:other">', {"<logo@example.com>": ("image/png", png)})
    assert out.count("data:image/png;base64,") == 1 and blocked == 1
    big = ("image/png", b"0" * (Z.MAX_INLINE_IMAGE + 1))
    assert Z.sanitize('<img src="cid:b">', {"b": big})[1] == 1
    assert Z.sanitize('<img src="cid:s">', {"s": ("image/svg+xml", b"<svg onload=alert(1)>")})[1] == 1


def test_formatting_survives_and_text_is_escaped():
    out, _ = Z.sanitize('<table width="100%"><tr><td align="center" style="color:#333;padding:4px">A &amp; B &lt;b&gt;</td></tr></table>')
    assert "<table" in out and "<td" in out and "A &amp; B &lt;b&gt;" in out and "color:#333" in out


def test_links_keep_their_text_and_lose_their_target():
    out, _ = Z.sanitize('<a href="https://shop.example.com/x?t=1">Click here</a>')
    assert "Click here" in out and "shop.example.com" not in out


def test_deep_nesting_and_huge_input_do_not_break_it():
    out, _ = Z.sanitize("<div>" * 5000 + "x" + "</div>" * 5000)
    assert out.count("<div>") <= Z.MAX_DEPTH
    big, _ = Z.sanitize("<p>y</p>" * 400_000)
    assert len(big) < 3 * Z.MAX_INPUT


@pytest.mark.parametrize("css", [
    "background:image-set('http://t.example.com/a.png' 1x)", "background:-webkit-image-set(url(http://t.example.com/a.png) 1x)",
    "-webkit-mask:image-set(\"http://t.example.com/a.png\" 1x)", "list-style-image:src('http://t.example.com/a.png')",
    "background:IMAGE-SET ( 'x' 1x )", "background:cross-fade(url(x), url(y), 50%)", "content:attr(data-x)",
    "position:sticky;top:0", "z-index:999", "margin-top:-400px", "margin:-1px", "left:-200px",
])
def test_css_that_can_fetch_or_overlay_is_dropped(css):
    out, _ = Z.sanitize(f'<div style="color:#111;{css}">x</div>')
    assert "image-set" not in out.lower() and "src(" not in out.lower() and "sticky" not in out and "z-index" not in out
    assert "-400" not in out and "margin" not in out and "left:" not in out and "color:#111" in out


def test_the_document_csp_sandboxes_the_response():
    assert Z.CSP.rstrip().endswith("sandbox")
