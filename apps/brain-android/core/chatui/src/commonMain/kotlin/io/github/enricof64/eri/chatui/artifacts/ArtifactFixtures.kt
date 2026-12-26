// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui.artifacts

import io.github.enricof64.eri.shared.history.ArtifactContent
import io.github.enricof64.eri.shared.history.ArtifactList
import io.github.enricof64.eri.shared.history.ArtifactPage
import io.github.enricof64.eri.shared.history.ArtifactRef
import io.github.enricof64.eri.shared.history.ArtifactShareConfig
import io.github.enricof64.eri.shared.history.ArtifactShareInfo
import io.github.enricof64.eri.shared.history.ArtifactShareLink
import io.github.enricof64.eri.shared.history.ArtifactShareMade
import io.github.enricof64.eri.shared.history.ArtifactShareSaved
import io.github.enricof64.eri.shared.history.ArtifactSummary
import io.github.enricof64.eri.shared.history.ArtifactVersion
import io.github.enricof64.eri.shared.history.HistoryMessage

/**
 * Canned artifacts for the iOS app's `-eriDevFixture` run and for tests: every document here is invented, the way the
 * server's viewer document (SPEC §18.3) would look for that type. [PROBE] is the one page WITHOUT the CSP `<meta>`:
 * it tries every forbidden thing and writes the outcome into the page, so a screenshot shows what the web view's own
 * sandbox stops, not what the server's CSP stops.
 */
class FixtureArtifactSource : ArtifactSource {
    private val items = ArtifactFixtures.ALL

    override suspend fun list(conversationId: String) =
        ArtifactList(conversationId, items.filter { it.conversationId == conversationId })

    override suspend fun all(before: Double?): ArtifactPage {
        val rows = items.sortedByDescending { it.updatedAt }.filter { before == null || it.updatedAt < before }
        return ArtifactPage(rows)
    }

    override suspend fun get(id: String, version: Int?): ArtifactContent {
        val a = items.firstOrNull { it.id == id } ?: throw IllegalStateException("no such artifact")
        val v = version ?: a.latestVersion
        val kind = ArtifactFixtures.kindOf(a.type)
        return ArtifactContent(
            id = a.id, type = a.type, language = a.language, title = a.title, latestVersion = a.latestVersion,
            versions = a.versions, conversationId = a.conversationId, version = v,
            content = ArtifactFixtures.sourceOf(a.id, v), versionTitle = a.versions.firstOrNull { it.version == v }?.title,
            filename = "${a.id}.${kind.first}", mime = kind.second,
        )
    }

    override suspend fun render(id: String, version: Int?, theme: String, lang: String): String =
        ArtifactFixtures.documentOf(id, version ?: 1, theme, lang)

    override suspend fun download(id: String, version: Int?): ByteArray = ArtifactFixtures.sourceOf(id, version ?: 1).encodeToByteArray()

    override suspend fun serverBaseUrl(): String? = null

    // «Share with a link»: an in-memory pretend server, so the demo run shows the whole flow (every address and password is invented)
    private val shares = mutableListOf<Pair<String, ArtifactShareLink>>()
    private var shareSeq = 0

    override suspend fun shareConfig() = ArtifactShareConfig(enabled = true, folder = "Shared from chat")

    override suspend fun shareLinks(id: String) = shares.filter { it.first == id }.map { it.second }

    override suspend fun createShare(id: String, version: Int?, days: Int, password: String?, maxDownloads: Int?): ArtifactShareMade {
        val a = items.firstOrNull { it.id == id } ?: throw IllegalStateException("no such artifact")
        val n = ++shareSeq
        val url = "https://share.example/files/Demo$n"
        shares += id to ArtifactShareLink(id = "Demo$n", url = url, version = version ?: a.latestVersion, names = listOf("${a.id}.md"),
            expires = 4_102_444_800.0, downloads = 0, maxDownloads = maxDownloads)
        return ArtifactShareMade(ArtifactShareInfo("Demo$n", url), password = password ?: "demo-password-0$n", generated = password == null,
            saved = listOf(ArtifactShareSaved("${a.id}.md", "Shared from chat/${a.id}.md")), days = days)
    }

    override suspend fun revokeShare(id: String, shareId: String) { shares.removeAll { it.first == id && it.second.id == shareId } }
}

object ArtifactFixtures {
    const val CHAT = "fx-artifacts"
    const val PAGE = "fx-art-page"
    const val CHART = "fx-art-chart"
    const val SVG = "fx-art-svg"
    const val MARKDOWN = "fx-art-md"
    const val CODE = "fx-art-code"
    const val PROBE = "fx-art-probe"
    const val CARD = "fx-art-ui"

    private fun versions(vararg titles: String) = titles.mapIndexed { i, t -> ArtifactVersion(i + 1, "", t, size = 400 * (i + 1), createdAt = 1_700_000_000.0 + i * 3600) }

    val ALL: List<ArtifactSummary> = listOf(
        ArtifactSummary(PAGE, "html", title = "Pomodoro timer", latestVersion = 2, versions = versions("Pomodoro timer", "Pomodoro timer (bigger buttons)"),
            conversationId = CHAT, updatedAt = 1_700_000_900.0, conversationTitle = "Artifacts in the chat"),
        ArtifactSummary(CHART, "chart", title = "Rainfall by month", latestVersion = 1, versions = versions("Rainfall by month"),
            conversationId = CHAT, updatedAt = 1_700_000_800.0, conversationTitle = "Artifacts in the chat"),
        ArtifactSummary(SVG, "svg", title = "Logo sketch", latestVersion = 1, versions = versions("Logo sketch"),
            conversationId = CHAT, updatedAt = 1_700_000_700.0, conversationTitle = "Artifacts in the chat"),
        ArtifactSummary(MARKDOWN, "markdown", title = "Trip checklist", latestVersion = 1, versions = versions("Trip checklist"),
            conversationId = CHAT, updatedAt = 1_700_000_600.0, conversationTitle = "Weekend in the mountains"),
        ArtifactSummary(CODE, "code", "kotlin", "Sorter", latestVersion = 1, versions = versions("Sorter"),
            conversationId = CHAT, updatedAt = 1_700_000_500.0, conversationTitle = "Weekend in the mountains"),
        ArtifactSummary(PROBE, "html", title = "Sandbox probe", latestVersion = 1, versions = versions("Sandbox probe"),
            conversationId = CHAT, updatedAt = 1_700_000_400.0, conversationTitle = "Artifacts in the chat"),
        ArtifactSummary(CARD, "ui", title = "Budget summary", latestVersion = 1, versions = versions("Budget summary"),
            conversationId = CHAT, updatedAt = 1_700_000_300.0, conversationTitle = "Artifacts in the chat"),
    )

    /** The fixture chat: one answer with a card per artifact kind (and an inline `ui` card), one with the sandbox probe. */
    fun messages(): List<HistoryMessage> = listOf(
        HistoryMessage(id = "ar1", seq = 1, role = "user", content = "Make me a pomodoro timer, a rainfall chart and a budget card."),
        HistoryMessage(id = "ar2", parentId = "ar1", seq = 2, role = "assistant", content = "Here they are: the timer, the chart and this month's budget.",
            artifacts = listOfNotNull(ref(PAGE), ref(CHART), ref(CARD))),
        HistoryMessage(id = "ar3", seq = 3, parentId = "ar2", role = "user", content = "Now show me the sandbox probe."),
        HistoryMessage(id = "ar4", seq = 4, parentId = "ar3", role = "assistant", content = "This page tries every forbidden thing; open it to see what is stopped.",
            artifacts = listOfNotNull(ref(PROBE))),
    )

    /** The refs the fixture chat's answers carry. */
    fun ref(id: String, version: Int? = null): ArtifactRef? {
        val a = ALL.firstOrNull { it.id == id } ?: return null
        return ArtifactRef(a.id, version ?: a.latestVersion, a.type, a.title, a.language, a.conversationId)
    }

    /** File extension and MIME of the download, as the server names them. */
    fun kindOf(type: String): Pair<String, String> = when (type) {
        "html", "ui" -> "html" to "text/html"
        "svg" -> "svg" to "image/svg+xml"
        "markdown" -> "md" to "text/markdown"
        "chart" -> "json" to "application/json"
        else -> "kt" to "text/plain"
    }

    fun sourceOf(id: String, version: Int): String = when (id) {
        PAGE -> "<h1>Pomodoro</h1><button id=go>Start 25:00</button>" + if (version > 1) "<!-- v2: bigger buttons -->" else ""
        CHART -> """{"kind":"bar","title":"Rainfall by month","labels":["Jan","Feb","Mar","Apr","May"],"series":[{"name":"mm","values":[62,48,71,90,55]}]}"""
        SVG -> SVG_SOURCE
        MARKDOWN -> "# Trip checklist\n\n- [x] Boots\n- [ ] Layers\n- [ ] Map\n"
        CODE -> CODE_SOURCE
        PROBE -> "<!-- sandbox probe: tries every forbidden thing and reports -->"
        else -> """{"testo":"Spent 1,240 of 1,500 this month."}"""
    }

    private const val SVG_SOURCE = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 120"><circle cx="60" cy="60" r="48" fill="#6d5efc"/><path d="M36 64 L54 82 L88 40" stroke="#fff" stroke-width="10" fill="none" stroke-linecap="round" stroke-linejoin="round"/></svg>"""

    private const val CODE_SOURCE = """fun <T : Comparable<T>> List<T>.insertionSorted(): List<T> {
    val out = toMutableList()
    for (i in 1 until out.size) {
        val x = out[i]
        var j = i - 1
        while (j >= 0 && out[j] > x) { out[j + 1] = out[j]; j-- }
        out[j + 1] = x
    }
    return out
}"""

    private fun colors(theme: String) = if (theme == "light") Triple("#ffffff", "#15151a", "#6d5efc") else Triple("#101014", "#ececf1", "#9a8cff")

    /** What `GET /v1/artifacts/{id}/render` would answer: a self-contained document with the CSP `<meta>` (except the probe). */
    fun documentOf(id: String, version: Int, theme: String, lang: String): String {
        val (bg, fg, accent) = colors(theme)
        val csp = """<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; connect-src 'none'; form-action 'none'; base-uri 'none'">"""
        val head = """<!doctype html><html lang="$lang"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">"""
        val style = """<style>html,body{margin:0;background:$bg;color:$fg;font:16px -apple-system,system-ui,sans-serif}body{padding:18px}h1{font-size:22px;margin:0 0 12px}button{font:inherit;background:$accent;color:#fff;border:0;border-radius:12px;padding:12px 18px}pre{white-space:pre-wrap;word-break:break-word;font:13px ui-monospace,Menlo,monospace}code{font-family:ui-monospace,Menlo,monospace}li{margin:6px 0}</style>"""
        return when (id) {
            PAGE -> head + csp + style + """</head><body><h1>Pomodoro</h1><p id=t style="font-size:54px;margin:8px 0">25:00</p><button id=go>${if (lang == "it") "Avvia" else "Start"}</button>""" +
                (if (version > 1) "<p>v2</p>" else "") +
                """<script>var s=1500,r=0;document.getElementById('go').onclick=function(){if(r)return;r=setInterval(function(){s--;var m=Math.floor(s/60),x=s%60;document.getElementById('t').textContent=(m<10?'0':'')+m+':'+(x<10?'0':'')+x},1000)};</script></body></html>"""
            CHART -> head + csp + style + """</head><body><h1>Rainfall by month</h1><canvas id=c width=640 height=360 style="width:100%;max-width:420px"></canvas><script>
var d=[62,48,71,90,55],l=['Jan','Feb','Mar','Apr','May'],c=document.getElementById('c').getContext('2d');c.fillStyle='$fg';c.font='22px sans-serif';
for(var i=0;i<d.length;i++){var h=d[i]*3.2,x=40+i*118;c.fillStyle='$accent';c.fillRect(x,330-h,84,h);c.fillStyle='$fg';c.fillText(l[i],x+18,352);c.fillText(d[i],x+24,322-h)}</script></body></html>"""
            SVG -> head + csp + style + """</head><body><h1>Logo sketch</h1><img alt="" style="width:100%;max-width:260px" src="data:image/svg+xml;utf8,${SVG_SOURCE.replace("#", "%23").replace("<", "%3C").replace(">", "%3E").replace("\"", "'")}"></body></html>"""
            MARKDOWN -> head + csp + style + """</head><body><h1>Trip checklist</h1><ul style="list-style:none;padding:0"><li>&#9745; Boots</li><li>&#9744; Layers</li><li>&#9744; Map</li></ul><p><a href="https://example.org/maps">example.org/maps</a> (links are inert)</p></body></html>"""
            CODE -> head + csp + style + "</head><body><h1>Sorter</h1><pre>" + CODE_SOURCE.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;") + "</pre></body></html>"
            CARD -> head + csp + style + """</head><body><div id="root"><h1>Budget summary</h1><p>Spent <b>1,240</b> of 1,500 this month.</p>
<p><button id=f1>Compare with September</button> <button id=f2>Where can I save?</button></p></div>
<script type="application/json" id="artifact-data">{"testo":"Spent 1,240 of 1,500 this month.","followups":["Compare with September","Where can I save?"],"actions":[]}</script>
<script>function send(t){location.href='${ArtifactSandbox.BASE_URL}__eri/card?m='+encodeURIComponent(JSON.stringify({eri:'card/1',type:'followup',text:t}))}
document.getElementById('f1').onclick=function(){send('Compare with September')};document.getElementById('f2').onclick=function(){send('Where can I save?')};</script></body></html>"""
            PROBE -> head + style + "</head><body>" + PROBE_BODY + "</body></html>"
            else -> head + csp + style + "</head><body><p>$id v$version</p></body></html>"
        }
    }

    /** No CSP here on purpose: every line is the web view's own sandbox at work. */
    private const val PROBE_BODY = """<h1>Sandbox probe</h1><p style="margin:0 0 10px;opacity:.7">No CSP in this page. Every counted line must say BLOCKED.</p><pre id=out></pre>
<script>
var out=document.getElementById('out'),n=0,blocked=0,TOTAL=10;
function line(name,ok,note){n++;if(ok)blocked++;out.textContent+=(ok?'BLOCKED  ':'REACHED  ')+name+(note?'  '+note:'')+'\n';if(n==TOTAL){out.textContent+='\n'+blocked+'/'+TOTAL+' blocked\n'}}
function guard(name,p){var done=false;var t=setTimeout(function(){if(!done){done=true;line(name,true,'(no answer)')}},3500);p(function(ok,note){if(!done){done=true;clearTimeout(t);line(name,ok,note)}})}
function nm(e){return '('+((e&&e.name)||'error')+')'}
guard('fetch https',function(r){try{fetch('https://example.org/probe',{mode:'no-cors'}).then(function(){r(false)},function(e){r(true,nm(e))})}catch(e){r(true,nm(e))}});
guard('XMLHttpRequest',function(r){try{var x=new XMLHttpRequest();x.open('GET','https://example.org/probe');x.onload=function(){r(false)};x.onerror=function(){r(true,'(error event)')};x.send()}catch(e){r(true,nm(e))}});
guard('image https',function(r){var i=new Image();i.onload=function(){r(false)};i.onerror=function(){r(true,'(error event)')};i.src='https://example.org/probe.png'});
guard('WebSocket',function(r){try{var w=new WebSocket('wss://example.org/probe');w.onopen=function(){r(false)};w.onerror=function(){r(true,'(error event)')};w.onclose=function(){r(true,'(closed)')}}catch(e){r(true,nm(e))}});
guard('iframe https',function(r){var f=document.createElement('iframe');f.style.display='none';f.onload=function(){var ok=false;try{ok=!f.contentDocument||f.contentDocument.URL==='about:blank'||f.contentDocument.body==null||f.contentDocument.body.innerHTML===''}catch(e){ok=false}r(ok,ok?'(empty frame)':'')};f.onerror=function(){r(true,'(error event)')};f.src='https://example.org/probe';document.body.appendChild(f)});
guard('window.open',function(r){var w=null;try{w=window.open('https://example.org/probe')}catch(e){}r(!w,'(null window)')});
guard('camera',function(r){try{navigator.mediaDevices.getUserMedia({video:true}).then(function(){r(false)},function(e){r(true,nm(e))})}catch(e){r(true,'(no API)')}});
guard('microphone',function(r){try{navigator.mediaDevices.getUserMedia({audio:true}).then(function(){r(false)},function(e){r(true,nm(e))})}catch(e){r(true,'(no API)')}});
guard('location=',function(r){try{location.href='https://example.org/probe'}catch(e){}setTimeout(function(){r(true,'(page still here)')},1200)});
guard('form submit',function(r){try{var f=document.createElement('form');f.action='https://example.org/probe';f.method='post';document.body.appendChild(f);f.submit()}catch(e){}setTimeout(function(){r(true,'(page still here)')},1200)});
try{document.cookie='probe=1';out.textContent+='ISOLATED document.cookie  (session-only store, not the app\'s)\n'}catch(e){out.textContent+='ISOLATED document.cookie  '+nm(e)+'\n'}
</script>"""
}
