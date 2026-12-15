# SPDX-License-Identifier: MPL-2.0
"""The viewer document of an artifact (SPEC §18.3): one self-contained HTML
page per (artifact, version), served by `GET /v1/artifacts/{id}/render` and
shown by the clients in a SANDBOXED frame (web: `<iframe sandbox="allow-scripts">`
without `allow-same-origin`; Android: a locked WebView).

Artifacts are untrusted model output. Defences, in layers:

1. HTTP header `Content-Security-Policy: sandbox allow-scripts; …` — even
   opened directly in a tab the page gets an OPAQUE origin: no cookies, no
   storage, no access to the dashboard; no forms, popups, top navigation.
2. `default-src 'none'`, `connect-src 'none'`: no network at all (no fetch,
   XHR, WebSocket, external scripts, styles, fonts or images; only `data:`/
   `blob:` images). The same policy is repeated in a `<meta>` so it also holds
   where headers do not exist (Android `loadDataWithBaseURL`).
3. Our own renderers (mermaid, markdown, chart) run with a per-response
   NONCE and no `'unsafe-inline'`: markup inside a diagram/document cannot run
   script (`<img onerror>` included). Only `html` artifacts — whose whole point
   is to run the model's script — get `'unsafe-inline'`, still with no network.
4. SVG is shown as an `<img>` (data URL): scripts in an image never run.

Libraries are vendored in `static/` (MIT, see static/README.md) and INLINED:
a sandboxed page has an opaque origin, so it could not load them from the
dashboard with the session cookie anyway — and no CDN is ever contacted (the
map viewer's MapLibre included, since the 2026-12 security pass).
"""
from __future__ import annotations

import base64
import html as _html
import json
import os
import secrets
from functools import lru_cache
from typing import Dict, Tuple

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
THEMES = ("light", "dark")


@lru_cache(maxsize=8)
def _lib(name: str) -> str:
    with open(os.path.join(STATIC, name), encoding="utf-8") as f:
        # never let a library close our <script> element early
        return f.read().replace("</script", "<\\/script")


def csp(type_: str, nonce: str, header: bool) -> str:
    script = "'unsafe-inline'" if type_ == "html" else f"'nonce-{nonce}'"
    # Map: page made only from server data; MapLibre is vendored and inlined (no CDN, V2-M3). In the web chat
    # the tiles arrive through the parent page (postMessage, see mem0-dashboard map-tiles-channel.js), so the
    # frame needs no network there; `connect-src 'self'` stays only for the Android viewer, whose WebView
    # fetches the same-path tile request itself. Without either, the offline SVG stays.
    if type_ == "map":
        script = f"'nonce-{nonce}'"
        style = "'unsafe-inline'"
        connect = "'self'"
        worker = "blob:"
        img = "data: blob:"
    else:
        style = "'unsafe-inline'"
        connect = "'none'"
        worker = "'none'"
        img = "data: blob:"
    parts = ["default-src 'none'", f"script-src {script}", f"style-src {style}",
             f"img-src {img}", "font-src data:", "media-src data: blob:",
             f"connect-src {connect}", "frame-src 'none'", f"worker-src {worker}",
             "object-src 'none'", "form-action 'none'", "base-uri 'none'"]
    if header:
        # `sandbox` and `frame-ancestors` only work as a header
        parts = ["sandbox allow-scripts"] + parts + ["frame-ancestors 'self'"]
    return "; ".join(parts)


def headers(type_: str, nonce: str) -> Dict[str, str]:
    return {"Content-Security-Policy": csp(type_, nonce, header=True),
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "Cross-Origin-Resource-Policy": "same-origin",
            "Permissions-Policy": "camera=(), microphone=(), geolocation=(), usb=(), "
                                  "payment=(), clipboard-read=(), display-capture=()"}


BASE_CSS = """
:root{color-scheme:light;--bg:#ffffff;--fg:#1d2330;--muted:#5d6678;--line:#e3e7ee;
--code:#f4f6fa;--accent:#2f6fdb}
:root[data-theme=dark]{color-scheme:dark;--bg:#14171d;--fg:#e6e9ef;--muted:#9aa3b5;
--line:#2a2f3a;--code:#1d2129;--accent:#7aa7ff}
html,body{margin:0;background:var(--bg);color:var(--fg);
font:15px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
#root{padding:16px;max-width:980px;margin:0 auto;box-sizing:border-box}
.err{color:#c0392b;white-space:pre-wrap;font-family:ui-monospace,monospace;font-size:13px}
"""

MD_CSS = """
#root{max-width:820px}
#root h1,#root h2,#root h3{line-height:1.25;margin:1.2em 0 .5em}
#root h1{font-size:1.7em}#root h2{font-size:1.35em;border-bottom:1px solid var(--line);padding-bottom:.2em}
#root a{color:var(--accent)}
#root code{background:var(--code);padding:.1em .35em;border-radius:4px;font-size:.9em;
font-family:ui-monospace,SFMono-Regular,Menlo,monospace}
#root pre{background:var(--code);padding:12px 14px;border-radius:8px;overflow:auto}
#root pre code{background:none;padding:0}
#root table{border-collapse:collapse;margin:1em 0;display:block;overflow:auto}
#root th,#root td{border:1px solid var(--line);padding:6px 10px;text-align:left}
#root blockquote{margin:1em 0;padding:.2em 1em;border-left:3px solid var(--line);color:var(--muted)}
#root img{max-width:100%}
#root li:has(> input[type=checkbox]){list-style:none;margin-left:-1.2em}
"""

CODE_CSS = """
#root{max-width:none;padding:0}
pre{margin:0;padding:14px 16px;font:13px/1.55 ui-monospace,SFMono-Regular,Menlo,monospace;
white-space:pre;overflow:auto;counter-reset:l}
"""

CHART_CSS = """
#root svg{display:block;font:12px system-ui,sans-serif}
#root .title{font-size:15px;font-weight:600;fill:var(--fg)}
#root .tick,#root .lg{fill:var(--muted)}#root .axis{fill:var(--muted);font-size:12px}
#root .grid{stroke:var(--line)}#root .zero{stroke:var(--muted)}
#root .pl{fill:#fff;font-weight:600}#root .slice{stroke:var(--bg);stroke-width:2}
#root .pt{stroke:var(--bg);stroke-width:1.5}
"""

MAP_CSS = """
#sum{padding:10px 16px;font-weight:600}
#map{height:62vh;min-height:280px;position:relative}
#map svg,#map .ml{position:absolute;inset:0;width:100%;height:100%}
#map .pin{width:24px;height:24px;border-radius:50%;background:var(--accent);color:#fff;border:2px solid #fff;
display:flex;align-items:center;justify-content:center;font:700 12px system-ui,sans-serif}
#stops{margin:0;padding:8px 16px 16px 40px;color:var(--muted)}
"""

# MapLibre GL JS 5.24.0 (BSD-3-Clause), vendored in static/ (maplibre-gl.js/.css, LICENSE.maplibre) and inlined like
# the other renderers. Its sha384 equals the SRI hash the page used to pin on the CDN (see static/README.md).
MAP_TILE_PROTOCOL = "map/1"      # postMessage protocol with the web chat (mem0-dashboard/js/chat/map-tiles-channel.js)

MERMAID_CSS = """
#root{max-width:none;display:flex;justify-content:center}
#root svg{max-width:100%;height:auto}
"""

ARCH_CSS = """
#root g.node{cursor:pointer}
#root g.node.arch-sel rect,#root g.node.arch-sel path,#root g.node.arch-sel polygon,#root g.node.arch-sel circle{stroke:var(--accent)!important;stroke-width:3px!important}
#root g.node:focus{outline:none}
#root g.node:focus-visible rect,#root g.node:focus-visible path,#root g.node:focus-visible polygon,#root g.node:focus-visible circle{stroke:var(--accent)!important;stroke-width:3px!important}
"""

ARCH_JS = """function arch(r){var svg=r.querySelector('svg');if(!svg)return;
var nodes={};svg.querySelectorAll('g.node').forEach(function(n){
var id=n.getAttribute('id');if(!id)return;var m=id.match(/flowchart-(.+)-\\d+$/);
if(!m)return;var aid=m[1];nodes[aid]=n;n.setAttribute('data-arch-id',aid);
n.setAttribute('tabindex','0');n.setAttribute('role','button');
var txt=n.textContent.trim();n.setAttribute('aria-label',txt);});
var clickData={};r.addEventListener('pointerdown',function(e){
if(e.target.closest('.pz-tools'))return;
var n=e.target.closest('g.node');
var id=n?n.getAttribute('data-arch-id'):null;
clickData[e.pointerId]={id:id,x:e.clientX,y:e.clientY};},true);
r.addEventListener('pointerup',function(e){
var d=clickData[e.pointerId];
if(!d)return;delete clickData[e.pointerId];
if(Math.hypot(e.clientX-d.x,e.clientY-d.y)>6)return;
if(d.id)pick(d.id);},true);
function pick(id){Object.keys(nodes).forEach(function(k){
nodes[k].classList.remove('arch-sel');});
if(id&&nodes[id])nodes[id].classList.add('arch-sel');send({type:'node',id:id});};
function send(m){m.eri='arch/1';
if(window.parent!==window)window.parent.postMessage(m,'*');};
document.addEventListener('keydown',function(e){
var n=e.target.closest('g.node');if(!n)return;
var id=n.getAttribute('data-arch-id');
if(e.key==='Enter'||e.key===' '){e.preventDefault();pick(id);}});
send({type:'ready'});
window.addEventListener('message',function(e){
if(e.source!==window.parent)return;var m=e.data;
if(!m||m.eri!=='arch/1')return;
if(m.type==='select'){
Object.keys(nodes).forEach(function(k){nodes[k].classList.remove('arch-sel');});
if(m.id&&nodes[m.id])nodes[m.id].classList.add('arch-sel');}
else if(m.type==='export'){
var clone=svg.cloneNode(true);
clone.setAttribute('xmlns','http://www.w3.org/2000/svg');
var vb=svg.viewBox?svg.viewBox.baseVal:null;
var vbx=vb?vb.x:0,vby=vb?vb.y:0,vbw=vb?vb.width:svg.getBBox().width,vbh=vb?vb.height:svg.getBBox().height;
clone.setAttribute('width',vbw);clone.setAttribute('height',vbh);
clone.querySelectorAll('g.node.arch-sel').forEach(function(n){n.classList.remove('arch-sel');});
var bgColor=window.getComputedStyle(document.documentElement).getPropertyValue('--bg').trim()||'#ffffff';
var bgRect=document.createElementNS('http://www.w3.org/2000/svg','rect');
bgRect.setAttribute('x',vbx);bgRect.setAttribute('y',vby);
bgRect.setAttribute('width',vbw);bgRect.setAttribute('height',vbh);
bgRect.setAttribute('fill',bgColor);clone.insertBefore(bgRect,clone.firstChild);
if(m.format==='svg'){
var svgStr=new XMLSerializer().serializeToString(clone);
send({type:'export',format:'svg',data:svgStr});}
else if(m.format==='png'){
try{var blob=new Blob([new XMLSerializer().serializeToString(clone)],{type:'image/svg+xml;charset=utf-8'});
var url=URL.createObjectURL(blob);var img=new Image();img.onload=function(){
var scale=Math.min(2,8000/Math.max(vbw,vbh));
var w=Math.round(vbw*scale),h=Math.round(vbh*scale);
var canvas=document.createElement('canvas');canvas.width=w;canvas.height=h;
var ctx=canvas.getContext('2d');ctx.scale(scale,scale);ctx.drawImage(img,0,0);
send({type:'export',format:'png',data:canvas.toDataURL('image/png')});
URL.revokeObjectURL(url);};
img.onerror=function(err){send({type:'export',format:'png',error:String(err)});URL.revokeObjectURL(url);};
img.src=url;}catch(err){send({type:'export',format:'png',error:String(err)});}}}});};
"""

# The «Architettura» page of a project (issue #355): a big diagram in a small
# frame (a phone). The page is the frame: drag to move, wheel or pinch to
# zoom, three buttons. A diagram that would be unreadable whole (a phone)
# opens at a readable size from its left edge; ⤢ shows it whole. Everything
# stays inside the sandbox, nonce'd.
PAN_CSS = """
html,body{height:100%;overflow:hidden}
#root{position:fixed;inset:0;max-width:none;padding:0;overflow:hidden;touch-action:none;cursor:grab}
#root.drag{cursor:grabbing}
#pz{position:absolute;left:0;top:0;transform-origin:0 0}
#pz svg{max-width:none!important;height:auto;display:block}
.pz-tools{position:fixed;right:10px;bottom:10px;display:flex;gap:6px}
.pz-tools button{width:36px;height:36px;border-radius:10px;border:1px solid var(--line);
background:var(--bg);color:var(--fg);font:600 18px/1 system-ui,sans-serif;cursor:pointer;
box-shadow:0 1px 3px rgba(0,0,0,.12)}
"""

PAN_LABELS = {"it": ("Ingrandisci", "Riduci", "Adatta alla finestra"),
              "en": ("Zoom in", "Zoom out", "Fit to window"),
              "fr": ("Agrandir", "Réduire", "Ajuster à la fenêtre")}

PAN_JS = """function pz(r,labels){var svg=r.querySelector('svg');if(!svg)return;
var vb=svg.viewBox&&svg.viewBox.baseVal,w=(vb&&vb.width)||svg.getBBox().width,h=(vb&&vb.height)||svg.getBBox().height;
svg.removeAttribute('style');svg.setAttribute('width',w);svg.setAttribute('height',h);
var g=document.createElement('div');g.id='pz';g.appendChild(svg);r.appendChild(g);
var s=1,x=0,y=0,pts={},last=null;
function ap(){g.style.transform='translate('+x+'px,'+y+'px) scale('+s+')';}
function fit(){var W=r.clientWidth,H=r.clientHeight;s=Math.min((W-16)/w,(H-16)/h,1.5);x=(W-w*s)/2;y=(H-h*s)/2;ap();}
function zm(f,cx,cy){var n=Math.max(0.1,Math.min(8,s*f));x=cx-(cx-x)*n/s;y=cy-(cy-y)*n/s;s=n;ap();}
r.addEventListener('wheel',function(e){e.preventDefault();var b=r.getBoundingClientRect();
zm(Math.exp(-e.deltaY*0.0015),e.clientX-b.left,e.clientY-b.top);},{passive:false});
function two(){var k=Object.keys(pts);if(k.length<2)return null;var a=pts[k[0]],b=pts[k[1]];
return{d:Math.hypot(a.x-b.x,a.y-b.y),x:(a.x+b.x)/2,y:(a.y+b.y)/2};}
r.addEventListener('pointerdown',function(e){if(e.target.closest('.pz-tools'))return;
r.setPointerCapture(e.pointerId);pts[e.pointerId]={x:e.clientX,y:e.clientY};last=two();r.classList.add('drag');});
r.addEventListener('pointermove',function(e){var p=pts[e.pointerId];if(!p)return;
var dx=e.clientX-p.x,dy=e.clientY-p.y;p.x=e.clientX;p.y=e.clientY;var t=two();
if(t&&last){var b=r.getBoundingClientRect();zm(t.d/(last.d||1),t.x-b.left,t.y-b.top);x+=t.x-last.x;y+=t.y-last.y;ap();last=t;}
else if(!t){x+=dx;y+=dy;ap();}});
function up(e){delete pts[e.pointerId];last=two();if(!Object.keys(pts).length)r.classList.remove('drag');}
r.addEventListener('pointerup',up);r.addEventListener('pointercancel',up);
var tb=document.createElement('div');tb.className='pz-tools';
[['+',function(){zm(1.25,r.clientWidth/2,r.clientHeight/2);},labels[0]],
['\u2212',function(){zm(0.8,r.clientWidth/2,r.clientHeight/2);},labels[1]],
['\u2922',fit,labels[2]]].forEach(function(b){var e=document.createElement('button');e.type='button';
e.textContent=b[0];e.title=b[2];e.setAttribute('aria-label',b[2]);e.onclick=b[1];tb.appendChild(e);});
r.appendChild(tb);window.addEventListener('resize',fit);fit();
if(s<0.45){s=0.6;x=8;y=(r.clientHeight-h*s)/2;ap();}}
"""

PDF_CSS = """
.card{display:flex;gap:16px;align-items:flex-start;border:1px solid var(--line);
border-radius:12px;padding:16px;max-width:560px;margin:24px auto}
.ico{flex:none;width:52px;height:64px;border-radius:6px;background:#c0392b;color:#fff;
font:700 14px system-ui,sans-serif;display:flex;align-items:center;justify-content:center}
.ico-docx{background:#2b579a}.ico-xlsx{background:#217346}.ico-pptx{background:#d24726}
.t{font-weight:600;font-size:16px;word-break:break-word}.m{color:var(--muted);font-size:13px}
.card p{margin:.6em 0 0}.card .h{color:var(--muted);font-size:13px}
"""

# The card's hint (SPEC §81), in the viewer's `lang`.
PDF_HINT = {"it": "Usa «Scarica» per salvare il PDF.",
            "en": "Use Download to save the PDF.",
            "fr": "Utilisez « Télécharger » pour enregistrer le PDF."}
# SPEC §867: any other file (`file` type)
FILE_HINT = {"it": "Usa «Scarica» per salvare il file.",
             "en": "Use Download to save the file.",
             "fr": "Utilisez « Télécharger » pour enregistrer le fichier."}
FILE_CSS = """
.card .pv{display:block;max-width:100%;max-height:60vh;margin:12px 0 0;border:1px solid var(--line);
border-radius:8px;object-fit:contain;background:#fff}
.ico-file{background:#5d6678;font-size:11px}
"""


def _json_script(data: object) -> str:
    """JSON safe inside <script type=application/json> (no `</script>`, no `<!--`)."""
    return (json.dumps(data, ensure_ascii=False)
            .replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def _page(type_: str, title: str, theme: str, nonce: str, css: str, body: str,
          lang: str) -> str:
    return ("<!doctype html>\n"
            f'<html lang="{_html.escape(lang)}" data-theme="{theme}"><head><meta charset="utf-8">'
            f'<meta http-equiv="Content-Security-Policy" content="{_html.escape(csp(type_, nonce, False))}">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f"<title>{_html.escape(title)}</title><style>{BASE_CSS}{css}</style></head>"
            f"<body>{body}</body></html>")


UI_CSS = """
#root{max-width:760px}
.ui-text{white-space:pre-wrap;margin:0}
#root .openui-overview-card{box-sizing:border-box;min-width:0}
"""

# The same card as a PNG for WhatsApp (openui_png.py): drawn at twice the
# size (sharp on a phone) in a 420 px wide layout, with room at the bottom.
UI_SHOT_CSS = """
html{zoom:2}
#root{padding-bottom:24px}
"""

# Visible English labels of the OpenUI components, per viewer language. Exact
# literals of the vendored bundle (0.2.1): a bundle update that changes them
# simply leaves them in English (tests/test_openui_render.py checks they exist).
UI_LABELS = {"it": (('children:"No data available"', 'children:"Nessun dato disponibile"'),
                    ('k?"Show less":"Show more"', 'k?"Mostra meno":"Mostra altro"'),
                    ('children:"Sources"', 'children:"Fonti"'),
                    ('children:"Related Queries"', 'children:"Domande correlate"')),
             "fr": (('children:"No data available"', 'children:"Aucune donnée"'),
                    ('k?"Show less":"Show more"', 'k?"Voir moins":"Voir plus"'),
                    ('children:"Sources"', 'children:"Sources"'),
                    ('children:"Related Queries"', 'children:"Questions associées"'))}


@lru_cache(maxsize=4)
def _openui_bundle(lang: str) -> str:
    js = _lib("openui-bundle.min.js")
    for old, new in UI_LABELS.get(lang, ()):
        js = js.replace(old, new)
    return js


# The card's ONE way out (#354): a tapped follow-up, only if its text is one
# of the follow-ups frozen with the card (`followups`), or a tapped action,
# only if label, tool and arguments match one frozen in `actions` (then just
# its id and the values of the form fields it declared), at most one every
# 0.8 s. An action is never run from here: the server makes it an approval. In a frame (web) it is a postMessage to the parent, which checks the
# source frame, the origin, the schema and the list again; at the top of a
# WebView (Android) it is a navigation to `artifact.invalid/__eri/card`, which
# the app refuses and reads (ArtifactCardChannel.kt). Anything else the
# renderer reports (other actions, URLs) goes nowhere. If the program does
# not render, the plain-text answer is shown instead.
# In a frame the card also reports its height (`{eri, type: 'size', h}`, an
# integer, only when it changes): the web chat shows the card INSIDE the
# message and sizes the frame to it, up to a cap. Nothing else travels with it.
UI_BOOT = """(function(){var r=document.getElementById('root');
var h=document.documentElement;h.setAttribute('data-openui-theme',h.getAttribute('data-theme')==='dark'?'dark':'light');
var d=JSON.parse(document.getElementById('artifact-data').textContent);
var last=0;function out(m){var now=Date.now();if(now-last<800)return;last=now;
if(window.parent!==window){window.parent.postMessage(m,'*');}
else{location.href='https://artifact.invalid/__eri/card?m='+encodeURIComponent(JSON.stringify(m));}}
function sp(s){return String(s).replace(/\\s+/g,' ').trim();}
function canon(o){if(Array.isArray(o))return '['+o.map(canon).join(',')+']';
if(o&&typeof o==='object')return '{'+Object.keys(o).sort().map(function(k){return JSON.stringify(k)+':'+canon(o[k]);}).join(',')+'}';
return JSON.stringify(typeof o==='string'?sp(o):o);}
function act(e){if(!e||e.type!=='continue_conversation')return;
var t=sp(e.humanFriendlyMessage||''),c=e.params&&e.params.context;
if(c===undefined){if((d.followups||[]).indexOf(t)>=0)out({eri:'card/1',type:'followup',text:t});return;}
if(!c||typeof c!=='object')return;
var a=(d.actions||[]).filter(function(x){return x.label===t&&x.tool===c.tool&&canon(x.args)===canon(c.args||{});})[0];
if(!a)return;var f={},fs=(e.formState&&e.formName&&e.formState[e.formName])||{};
(a.campi||[]).forEach(function(k){var v=fs[k]&&fs[k].value;if(typeof v==='string'&&v.trim())f[k]=v.slice(0,200);});
out({eri:'card/1',type:'action',id:a.id,form:f});}
function fb(){r.innerHTML='';var p=document.createElement('p');p.className='ui-text';p.textContent=d.testo||'';r.appendChild(p);}
try{var O=window.__OpenUI;O.createRoot(r).render(O.React.createElement(O.Renderer,{response:d.openui,
library:O.openuiChatLibrary,isStreaming:false,onAction:act,
onError:function(e){if(e&&e.length&&!r.textContent.trim())fb();}}));
setTimeout(function(){if(!r.textContent.trim())fb();},2000);}catch(e){fb();}
var n=0,iv=setInterval(function(){if(r.textContent.trim()||++n>60){clearInterval(iv);
setTimeout(function(){window.__eriReady=true;},250);}},50);
if(window.parent!==window){var lh=0,q=0;function sz(){q=0;
var hh=Math.ceil(Math.max(r.offsetHeight,r.scrollHeight)+r.offsetTop);
if(hh>0&&Math.abs(hh-lh)>1){lh=hh;window.parent.postMessage({eri:'card/1',type:'size',h:hh},'*');}}
function later(){if(!q)q=requestAnimationFrame(sz);}
if(window.ResizeObserver)new ResizeObserver(later).observe(r);
window.addEventListener('load',later);setTimeout(later,300);later();}})();"""


# The map viewer (SPEC §102). Data and settings come from two JSON elements;
# the script draws an offline SVG first, then — where the network is allowed
# — swaps it for a MapLibre map (vendored, inlined) on this server's tiles.
MAP_JS = r"""(function(){
var NS='http://www.w3.org/2000/svg',m=document.getElementById('map');
function J(id){try{return JSON.parse(document.getElementById(id).textContent);}catch(e){return null;}}
var D=J('artifact-data')||{},C=J('map-config')||{};
var L=Array.isArray(D.line)?D.line:[],P=Array.isArray(D.polygon)?D.polygon:[],S=Array.isArray(D.stops)?D.stops:[];
document.getElementById('sum').textContent=D.summary||'';
var ol=document.getElementById('stops');
S.forEach(function(s,i){var li=document.createElement('li');li.value=s.n||i+1;li.textContent=String(s.name||'');ol.appendChild(li);});
var all=L.concat(P).concat(S.map(function(s){return [s.lon,s.lat];})).filter(function(c){
  return c&&isFinite(c[0])&&isFinite(c[1]);});
if(!all.length){m.className='err';m.textContent=C.empty||'No coordinates';return;}
var x0=1/0,x1=-1/0,y0=1/0,y1=-1/0;
all.forEach(function(c){x0=Math.min(x0,c[0]);x1=Math.max(x1,c[0]);y0=Math.min(y0,c[1]);y1=Math.max(y1,c[1]);});
var k=Math.cos((y0+y1)/2*Math.PI/180),w=Math.max((x1-x0)*k,0.01),h=Math.max(y1-y0,0.01),pd=Math.max(w,h)*0.08;
function X(c){return ((c[0]-x0)*k+pd).toFixed(5);}function Y(c){return ((y1-c[1])+pd).toFixed(5);}
function pts(a){return a.map(function(c){return X(c)+','+Y(c);}).join(' ');}
var svg=document.createElementNS(NS,'svg');
svg.setAttribute('viewBox','0 0 '+(w+2*pd)+' '+(h+2*pd));svg.setAttribute('preserveAspectRatio','xMidYMid meet');
var r=Math.max(w,h)/40;
function el(t,a){var e=document.createElementNS(NS,t);for(var n in a)e.setAttribute(n,a[n]);svg.appendChild(e);return e;}
if(P.length)el('polygon',{points:pts(P),fill:C.accent,'fill-opacity':'0.25',stroke:C.accent,'stroke-width':'2','vector-effect':'non-scaling-stroke'});
if(L.length)el('polyline',{points:pts(L),fill:'none',stroke:C.accent,'stroke-width':'4','stroke-linejoin':'round','stroke-linecap':'round','vector-effect':'non-scaling-stroke'});
S.forEach(function(s,i){var c=[s.lon,s.lat];el('circle',{cx:X(c),cy:Y(c),r:r,fill:C.accent,stroke:'#fff','stroke-width':'1.5','vector-effect':'non-scaling-stroke'});
  var t=el('text',{x:X(c),y:Y(c),dy:'0.35em','text-anchor':'middle',fill:'#fff','font-size':r*1.2,'font-weight':'700','font-family':'system-ui,sans-serif'});
  t.textContent=String(s.n||i+1);});
m.appendChild(svg);
if(typeof maplibregl==='undefined')return;
try{
  var sources={},layers=[{id:'bg',type:'background',paint:{'background-color':C.bg}}];
  if(C.tiles){
    // inside the web chat's frame the PARENT fetches the tile (cookie and path of the dashboard) and posts it
    // back; alone (Android viewer, a direct tab) the page asks this server's own path, as before
    var bridged=window.parent&&window.parent!==window,pend={},seq=0;
    var pre=location.pathname.indexOf('/v1/')>0?location.pathname.split('/v1/')[0]:'';
    if(bridged){
      window.addEventListener('message',function(e){
        var d=e.data;if(e.source!==window.parent||!d||d.eri!==C.proto||d.type!=='tile')return;
        var q=pend[d.id];if(!q)return;delete pend[d.id];clearTimeout(q.t);
        if(d.status===200&&d.data instanceof ArrayBuffer)q.ok({data:d.data});
        else if(d.status===204)q.ok({data:new ArrayBuffer(0)});
        else q.no(new Error('tile '+d.status));});
      maplibregl.addProtocol('eritile',function(prm){return new Promise(function(ok,no){
        var m=/^eritile:\/\/t\/(\d+)\/(\d+)\/(\d+)$/.exec(prm.url);if(!m){no(new Error('bad tile'));return;}
        var id=++seq;pend[id]={ok:ok,no:no,t:setTimeout(function(){delete pend[id];no(new Error('tile timeout'));},10000)};
        window.parent.postMessage({eri:C.proto,type:'tile',id:id,z:+m[1],x:+m[2],y:+m[3]},'*');});});
    }
    sources.b={type:'vector',tiles:[bridged?'eritile://t/{z}/{x}/{y}':location.protocol+'//'+location.host+pre+'/v1/map/tiles/{z}/{x}/{y}.mvt'],maxzoom:15,
      attribution:'© OpenStreetMap'};
    layers.push({id:'earth',type:'fill',source:'b','source-layer':'earth',paint:{'fill-color':C.earth}},
      {id:'landuse',type:'fill',source:'b','source-layer':'landuse',paint:{'fill-color':C.landuse,'fill-opacity':0.35}},
      {id:'water',type:'fill',source:'b','source-layer':'water',paint:{'fill-color':C.water}},
      {id:'roads',type:'line',source:'b','source-layer':'roads',paint:{'line-color':C.road,
        'line-width':['interpolate',['linear'],['zoom'],5,0.5,10,1.5,14,4]}},
      {id:'boundaries',type:'line',source:'b','source-layer':'boundaries',paint:{'line-color':'#9a8fb0','line-dasharray':[3,2]}});}
  if(P.length){sources.area={type:'geojson',data:{type:'Feature',properties:{},geometry:{type:'Polygon',coordinates:[P]}}};
    layers.push({id:'area',type:'fill',source:'area',paint:{'fill-color':C.accent,'fill-opacity':0.25}},
      {id:'area-line',type:'line',source:'area',paint:{'line-color':C.accent,'line-width':2}});}
  if(L.length){sources.route={type:'geojson',data:{type:'Feature',properties:{},geometry:{type:'LineString',coordinates:L}}};
    layers.push({id:'route',type:'line',source:'route',layout:{'line-join':'round','line-cap':'round'},
      paint:{'line-color':C.accent,'line-width':5}});}
  var box=document.createElement('div');box.className='ml';m.appendChild(box);
  var map=new maplibregl.Map({container:box,style:{version:8,sources:sources,layers:layers},
    bounds:[[x0,y0],[x1,y1]],fitBoundsOptions:{padding:40,maxZoom:14},attributionControl:{compact:true}});
  S.forEach(function(s,i){var d=document.createElement('div');d.className='pin';d.textContent=String(s.n||i+1);
    new maplibregl.Marker({element:d}).setLngLat([s.lon,s.lat]).addTo(map);});
  map.on('load',function(){if(svg.parentNode)svg.parentNode.removeChild(svg);});
  map.on('error',function(){if(!map.loaded()&&box.parentNode)box.parentNode.removeChild(box);});
}catch(e){}
})();"""

MAP_COLORS = {"light": {"accent": "#2f6fdb", "bg": "#eef0f3", "earth": "#f7f5f0", "water": "#aad3df",
                        "landuse": "#dfe9d6", "road": "#ffffff"},
              "dark": {"accent": "#7aa7ff", "bg": "#14171d", "earth": "#1e222a", "water": "#1b3a4b",
                       "landuse": "#23302a", "road": "#3a4050"}}
MAP_EMPTY = {"it": "Nessuna coordinata", "fr": "Aucune coordonn\u00e9e", "en": "No coordinates"}


def _map_page(title: str, theme: str, nonce: str, content: str, lang: str) -> str:
    """A route/isochrone map: offline SVG first, MapLibre on top where it loads."""
    try:
        data = json.loads(content)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        body = '<div id="root" class="err">Invalid map data</div>'
        return _page("map", title, theme, nonce, MAP_CSS, body, lang)
    cfg = dict(MAP_COLORS["dark" if theme == "dark" else "light"],
               tiles=bool((os.getenv("MAP_TILES_URL") or "").strip()), nonce=nonce,
               proto=MAP_TILE_PROTOCOL, empty=MAP_EMPTY.get(lang, MAP_EMPTY["en"]))
    body = ('<div id="sum"></div><div id="map"></div><ol id="stops"></ol>'
            f'<script type="application/json" id="artifact-data">{_json_script(data)}</script>'
            f'<script type="application/json" id="map-config">{_json_script(cfg)}</script>'
            f'<script nonce="{nonce}">{_lib("maplibre-gl.js")}</script>'
            f'<script nonce="{nonce}">{MAP_JS}</script>')
    return _page("map", title, theme, nonce, MAP_CSS + _lib("maplibre-gl.css"), body, lang)


def _ui_page(title: str, theme: str, nonce: str, content: str, lang: str, shot: bool = False) -> str:
    """Issue #354: an OpenUI card, drawn by the vendored OpenUI browser bundle
    (React + renderer + components, MIT), nonce'd, no network. Its plain-text
    answer is the fallback (no script, invalid program, renderer error)."""
    from .. import card_actions, openui
    try:
        data = json.loads(content)
        src = {"openui": str(data.get("openui") or ""), "testo": str(data.get("testo") or ""),
               "followups": openui.followups(content),
               "actions": [{k: a.get(k) for k in ("id", "label", "tool", "args", "campi")}
                           for a in card_actions.frozen(content)]}
    except (ValueError, AttributeError):
        src = {"openui": "", "testo": openui.as_text(content), "followups": [], "actions": []}
    body = (f'<div id="root"><noscript><p class="ui-text">{_html.escape(src["testo"])}</p></noscript></div>'
            f'<script type="application/json" id="artifact-data">{_json_script(src)}</script>'
            f'<style>{_lib("openui-styles.css")}</style>'
            f'<script nonce="{nonce}">{_openui_bundle(lang)}</script>'
            f'<script nonce="{nonce}">{UI_BOOT}</script>')
    return _page("ui", title, theme, nonce, UI_CSS + (UI_SHOT_CSS if shot else ""), body, lang)


def document(art: Dict[str, object], version: Dict[str, object], theme: str = "light",
             lang: str = "en", pan: bool = False, shot: bool = False, bridge: bool = False) -> Tuple[str, str]:
    """(html, nonce) for one artifact version. `pan`: a mermaid diagram that
    fills the frame and can be moved and zoomed (the «Architettura» page).
    `bridge`: enable interactivity on mermaid nodes (requires `pan=True`): node
    selection, keyboard navigation, and postMessage communication with parent frame.
    `shot`: a `ui` card laid out for a PNG (openui_png.py)."""
    theme = theme if theme in THEMES else "light"
    type_ = str(version.get("type") or art.get("type"))
    title = str(version.get("title") or art.get("title") or "")
    content = str(version.get("content") or "")
    nonce = secrets.token_urlsafe(18)
    if type_ == "html":
        # The model's own page, as written, behind the policy. The <meta> goes
        # first: the parser puts it in <head> whatever the content looks like.
        meta = (f'<meta http-equiv="Content-Security-Policy" '
                f'content="{_html.escape(csp(type_, nonce, False))}">')
        return meta + "\n" + content, nonce
    if type_ == "svg":
        data = base64.b64encode(content.encode()).decode()
        body = (f'<div id="root"><img alt="{_html.escape(title)}" '
                f'src="data:image/svg+xml;base64,{data}" '
                'style="display:block;width:min(100%,720px);max-height:calc(100vh - 32px);'
                'height:auto;margin:0 auto;object-fit:contain"></div>')
        return _page(type_, title, theme, nonce, "", body, lang), nonce
    if type_ == "code":
        body = f'<div id="root"><pre><code>{_html.escape(content)}</code></pre></div>'
        return _page(type_, title, theme, nonce, CODE_CSS, body, lang), nonce
    if type_ in ("pdf", "docx", "xlsx", "pptx", "file"):
        # SPEC §81: no PDF viewer inside the sandbox (plugins and object-src
        # are off): a static card; the client's Download button saves it.
        # SPEC §867: a file handed over by `send_file` may carry a raster preview (an <img> of a data: URI made by the
        # server from a re-encoded image or the first page of a PDF): the only thing this frame ever draws of it.
        size = int(version.get("size") or 0)
        kb = f"{max(1, round(size / 1024))} KB" if size < 1024 * 1024 else \
            f"{size / 1024 / 1024:.1f} MB"
        if type_ == "file":
            fname = str(version.get("filename") or title)
            ext = fname.rsplit(".", 1)[-1].upper() if "." in fname else ""
            badge = ext if 1 <= len(ext) <= 4 and ext.isalnum() else "FILE"
            hint = FILE_HINT.get(lang, FILE_HINT["en"])
        else:
            badge = type_.upper()
            hint = PDF_HINT.get(lang, PDF_HINT["en"]).replace("PDF", type_.upper())
        pv = ""
        raw, pmime = version.get("preview"), str(version.get("preview_mime") or "")
        if raw and pmime in ("image/jpeg", "image/png"):
            pv = (f'<img class="pv" alt="" src="data:{pmime};base64,'
                  f'{base64.b64encode(bytes(raw)).decode()}">')
        cls = f"ico-{type_}" if type_ != "file" else "ico-file"
        pages = ""
        if type_ == "pdf" and version.get("data") is not None:
            # SPEC §938: the pages themselves, as inline images (the card above stays, with the client's Download/Share).
            # Any failure leaves the plain card with a one-line reason: never an error screen.
            from . import pdf_preview
            res = pdf_preview.preview(bytes(version["data"]))
            if res.pages:
                pages, pv = pdf_preview.pages_html(res, lang), ""
            elif res.reason and res.reason != "off":
                hint += " " + pdf_preview.reason_text(res.reason, lang)
        body = (f'<div id="root"><div class="card"><div class="ico {cls}">{_html.escape(badge)}</div><div>'
                f'<div class="t">{_html.escape(title)}</div>'
                f'<div class="m">{_html.escape(kb)}</div>'
                f'<p>{_html.escape(content)}</p>{pv}<p class="h">{_html.escape(hint)}</p>'
                f'</div></div>{pages}</div>')
        css = PDF_CSS + FILE_CSS
        if pages:
            from . import pdf_preview
            css += pdf_preview.PREVIEW_CSS
        return _page(type_, title, theme, nonce, css, body, lang), nonce
    if type_ == "ui":
        return _ui_page(title, theme, nonce, content, lang, shot), nonce
    if type_ == "map":
        return _map_page(title, theme, nonce, content, lang), nonce
    data = f'<script type="application/json" id="artifact-data">{_json_script(content if type_ != "chart" else json.loads(content))}</script>'
    if type_ == "markdown":
        boot = ("(function(){var r=document.getElementById('root');try{"
                "var src=JSON.parse(document.getElementById('artifact-data').textContent);"
                # raw HTML in the markdown is shown as text, never parsed
                "var esc=function(t){return String(t).replace(/&/g,'&amp;').replace(/</g,'&lt;')"
                ".replace(/>/g,'&gt;');};"
                "marked.use({renderer:{html:function(t){return esc(t.text||t.raw||'');}}});"
                "r.innerHTML=marked.parse(src,{gfm:true});"
                "r.querySelectorAll('a[href]').forEach(function(a){if(!/^#/.test(a.getAttribute('href')))"
                "a.removeAttribute('href');});"
                "}catch(e){r.className='err';r.textContent=String(e);}})();")
        body = (f'<div id="root"></div>{data}<script nonce="{nonce}">{_lib("marked.umd.js")}</script>'
                f'<script nonce="{nonce}">{boot}</script>')
        return _page(type_, title, theme, nonce, MD_CSS, body, lang), nonce
    if type_ == "chart":
        body = (f'<div id="root"></div>{data}'
                f'<script nonce="{nonce}">{_lib("chart.js")}</script>')
        return _page(type_, title, theme, nonce, CHART_CSS, body, lang), nonce
    if type_ == "mermaid":
        mtheme = "dark" if theme == "dark" else "default"
        boot = ("(async function(){var r=document.getElementById('root');try{"
                "var src=JSON.parse(document.getElementById('artifact-data').textContent);"
                f"mermaid.initialize({{startOnLoad:false,securityLevel:'strict',theme:'{mtheme}',"
                "htmlLabels:false,flowchart:{htmlLabels:false"
                # a service name is one line, not wrapped at 200 px
                + (",wrappingWidth:400" if pan else "") + "}});"
                "var out=await mermaid.render('artifact-diagram',src);r.innerHTML=out.svg;"
                + (f"pz(r,{json.dumps(PAN_LABELS.get(lang, PAN_LABELS['en']))});" if pan else "")
                + ("arch(r);" if bridge and pan else "")
                + "}catch(e){r.className='err';r.textContent='Mermaid: '+((e&&e.message)||e);}})();")
        body = (f'<div id="root"></div>{data}<script nonce="{nonce}">{_lib("mermaid.tiny.js")}</script>'
                + (f'<script nonce="{nonce}">{PAN_JS}</script>' if pan else "")
                + (f'<script nonce="{nonce}">{ARCH_JS}</script>' if pan and bridge else "")
                + f'<script nonce="{nonce}">{boot}</script>')
        css = MERMAID_CSS + (PAN_CSS if pan else "") + (ARCH_CSS if pan and bridge else "")
        return _page(type_, title, theme, nonce, css, body, lang), nonce
    raise ValueError(type_)
