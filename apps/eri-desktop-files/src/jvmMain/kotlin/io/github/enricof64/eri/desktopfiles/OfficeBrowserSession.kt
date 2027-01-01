// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import io.github.enricof64.eri.files.EditSession
import io.github.enricof64.eri.files.EditorLoad
import io.github.enricof64.eri.files.OfficeEditing
import java.io.BufferedInputStream
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.net.URLDecoder
import java.security.SecureRandom
import java.util.concurrent.Executors

/** The words of the host page (the editor itself has its own): the app gives them in the person's language. */
class BrowserEditorTexts(val title: String, val note: String, val direct: String)

/**
 * The document editor on the Mac, in the default browser. There is no WebView in Compose Desktop that is both maintained and
 * small, so the app serves ONE page on the loopback interface and opens it:
 *  - the page holds the editor in a frame and POSTs the session form to it (the token travels in a request body, never in an address);
 *  - the page keeps a long-poll open to this session and relays what the app sends: a renewed token ([token]) and the save request
 *    ([save]), as the same postMessage texts the phones use ([OfficeEditing.tokenMessage] / [OfficeEditing.saveMessage]), sent only
 *    to the editor's origin;
 *  - the server answers `GET` only, on 127.0.0.1, under an unguessable path, for a `Host` of its own (so a web page cannot reach it
 *    through DNS rebinding), and stops when the screen closes ([close]).
 * If the editor refuses to sit in a frame, `direct` opens it on its own page (it cannot be handed a renewed token then).
 */
class OfficeBrowserSession(private val load: EditorLoad, private val texts: BrowserEditorTexts) {
    @Suppress("PLATFORM_CLASS_MAPPED_TO_KOTLIN") private val lock = java.lang.Object()
    private val messages = ArrayList<String>()
    private var fields: MutableList<Pair<String, String>> = parseForm(load.postBody).toMutableList()
    private var server: ServerSocket? = null
    private var key = ""
    private val pool = Executors.newCachedThreadPool { r -> Thread(r, "eri-office-loopback").apply { isDaemon = true } }
    @Volatile private var closed = false

    /** Starts listening; the address to open in the browser, or null when the loopback socket cannot be made. */
    fun start(): String? = try {
        val ss = ServerSocket(0, 16, InetAddress.getLoopbackAddress())
        server = ss
        key = randomKey()
        pool.execute { acceptLoop(ss) }
        "http://127.0.0.1:${ss.localPort}/s/$key/"
    } catch (e: Exception) { null }

    /** A renewed token for the editor: the next page load uses it too. */
    fun token(s: EditSession) = synchronized(lock) {
        fields = fields.map { (k, v) -> when (k) { "access_token" -> k to s.accessToken; "access_token_ttl" -> k to s.accessTokenTtl.toString(); else -> k to v } }.toMutableList()
        messages.add(OfficeEditing.tokenMessage(s)); lock.notifyAll()
    }

    /** Asks the editor to save (before the screen closes). */
    fun save() = synchronized(lock) { messages.add(OfficeEditing.saveMessage()); lock.notifyAll() }

    fun close() {
        closed = true
        synchronized(lock) { lock.notifyAll() }
        runCatching { server?.close() }
        pool.shutdownNow()
    }

    private fun acceptLoop(ss: ServerSocket) {
        while (!closed) {
            val c = try { ss.accept() } catch (e: Exception) { return }
            try { pool.execute { serve(c) } } catch (e: Exception) { runCatching { c.close() } }
        }
    }

    private fun serve(c: Socket) {
        c.use { s ->
            s.soTimeout = 10_000
            val req = readRequest(BufferedInputStream(s.getInputStream())) ?: return
            val out = s.getOutputStream()
            val port = server?.localPort ?: return
            val hostOk = req.host == "127.0.0.1:$port" || req.host == "localhost:$port"
            val prefix = "/s/$key/"
            val r = when {
                req.method != "GET" -> Reply(405, "text/plain", "no")
                !hostOk || !req.path.startsWith(prefix) -> Reply(404, "text/plain", "no")
                else -> when (req.path.removePrefix(prefix)) {
                    "" -> Reply(200, "text/html; charset=utf-8", page(direct = false), csp())
                    "direct" -> Reply(200, "text/html; charset=utf-8", page(direct = true), csp())
                    "poll" -> Reply(200, "application/json", poll(req.query["after"]?.toIntOrNull() ?: 0))
                    else -> Reply(404, "text/plain", "no")
                }
            }
            out.write(r.bytes()); out.flush()
        }
    }

    /** Waits (at most 20 s) for a message after number [after]; {"seq":N,"msgs":[...]}. */
    private fun poll(after: Int): String {
        val deadline = System.currentTimeMillis() + 20_000
        synchronized(lock) {
            while (!closed && messages.size <= after) {
                val left = deadline - System.currentTimeMillis()
                if (left <= 0) break
                lock.wait(left)
            }
            val from = after.coerceIn(0, messages.size)
            return "{\"seq\":${messages.size},\"msgs\":[" + messages.subList(from, messages.size).joinToString(",") { jsString(it) } + "]}"
        }
    }

    private fun csp() = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-src ${load.origin}; form-action ${load.origin}; connect-src 'self'; base-uri 'none'"

    private fun page(direct: Boolean): String {
        val snapshot = synchronized(lock) { fields.toList() }
        return hostPage(load, snapshot, texts, direct)
    }

    internal class Reply(val status: Int, val type: String, val body: String, val csp: String? = null) {
        fun bytes(): ByteArray {
            val b = body.toByteArray(Charsets.UTF_8)
            val head = buildString {
                append("HTTP/1.1 $status ${if (status == 200) "OK" else "Error"}\r\nContent-Type: $type\r\nContent-Length: ${b.size}\r\n")
                append("Cache-Control: no-store\r\nReferrer-Policy: no-referrer\r\nX-Content-Type-Options: nosniff\r\nConnection: close\r\n")
                if (csp != null) append("Content-Security-Policy: $csp\r\n")
                append("\r\n")
            }
            return head.toByteArray(Charsets.ISO_8859_1) + b
        }
    }

    internal class Request(val method: String, val path: String, val query: Map<String, String>, val host: String)

    companion object {
        private fun randomKey(): String { val b = ByteArray(24); SecureRandom().nextBytes(b); return b.joinToString("") { "%02x".format(it) } }

        /** The request line and the `Host` header; null for anything malformed or larger than 8 KB of head. */
        internal fun readRequest(input: java.io.InputStream): Request? {
            val head = StringBuilder()
            var last4 = 0
            while (head.length < 8192) {
                val b = input.read()
                if (b < 0) return null
                head.append(b.toChar())
                last4 = (last4 shl 8) or b
                if (last4 == 0x0D0A0D0A) break
            }
            if (last4 != 0x0D0A0D0A) return null
            val lines = head.toString().split("\r\n")
            val parts = lines[0].split(" ")
            if (parts.size != 3 || !parts[2].startsWith("HTTP/1.")) return null
            val host = lines.drop(1).firstOrNull { it.startsWith("Host:", ignoreCase = true) }?.substringAfter(':')?.trim().orEmpty()
            val raw = parts[1]
            val path = raw.substringBefore('?')
            val q = raw.substringAfter('?', "").split('&').filter { it.contains('=') }.associate { it.substringBefore('=') to it.substringAfter('=') }
            return Request(parts[0], path, q, host)
        }

        /** `a=b&c=d` (form-urlencoded) as pairs; empty for null. */
        fun parseForm(body: String?): List<Pair<String, String>> =
            body.orEmpty().split('&').filter { it.isNotEmpty() }.map {
                URLDecoder.decode(it.substringBefore('='), "UTF-8") to URLDecoder.decode(it.substringAfter('=', ""), "UTF-8")
            }

        fun esc(s: String): String = buildString { for (ch in s) when (ch) { '&' -> append("&amp;"); '<' -> append("&lt;"); '>' -> append("&gt;"); '"' -> append("&quot;"); '\'' -> append("&#39;"); else -> append(ch) } }

        /** A JavaScript/JSON string literal that cannot end a script block or an attribute. */
        fun jsString(s: String): String = buildString {
            append('"')
            for (ch in s) when {
                ch == '"' -> append("\\\""); ch == '\\' -> append("\\\\"); ch == '\n' -> append("\\n"); ch == '\r' -> append("\\r")
                ch == '<' || ch == '>' || ch == '&' || ch == '\'' || ch == ' ' || ch == ' ' || ch.code < 0x20 -> append("\\u%04x".format(ch.code))
                else -> append(ch)
            }
            append('"')
        }

        /** The host page: the session form posted into a frame (or into the page itself when [direct]) and the relay of what the app sends. */
        fun hostPage(load: EditorLoad, fields: List<Pair<String, String>>, texts: BrowserEditorTexts, direct: Boolean): String {
            val target = if (direct) "_self" else "editor"
            val inputs = fields.joinToString("") { (k, v) -> "<input type=\"hidden\" name=\"${esc(k)}\" value=\"${esc(v)}\">" }
            val form = if (load.postBody != null) "<form id=\"f\" method=\"POST\" action=\"${esc(load.url)}\" target=\"$target\">$inputs</form>" else ""
            val frame = if (direct) "" else "<iframe name=\"editor\" id=\"editor\" ${if (load.postBody == null) "src=\"${esc(load.url)}\" " else ""}allow=\"\" referrerpolicy=\"no-referrer\"></iframe>"
            val bar = if (direct) "" else "<div id=\"bar\">${esc(texts.note)} <a href=\"direct\">${esc(texts.direct)}</a></div>"
            val script = if (direct) "var f=document.getElementById('f');if(f)f.submit();"
            else "var O=${jsString(load.origin)};var fr=document.getElementById('editor');var f=document.getElementById('f');if(f)f.submit();" +
                "var after=0;function go(){fetch('poll?after='+after,{cache:'no-store'}).then(function(r){return r.json()}).then(function(j){after=j.seq;" +
                "(j.msgs||[]).forEach(function(m){if(fr&&fr.contentWindow)fr.contentWindow.postMessage(m,O)});go()}).catch(function(){setTimeout(go,3000)})}go();"
            return "<!doctype html><html><head><meta charset=\"utf-8\"><meta name=\"referrer\" content=\"no-referrer\"><title>${esc(texts.title)}</title>" +
                "<style>html,body{margin:0;height:100%;font-family:system-ui,sans-serif}#bar{font-size:13px;padding:6px 12px;background:#eef}#editor{border:0;width:100%;height:calc(100% - 32px)}</style></head>" +
                "<body>$bar$form$frame<script>$script</script></body></html>"
        }
    }
}
