// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.artifacts

import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.net.HttpURLConnection
import java.net.URL

/**
 * Fetches what [ArtifactMapNetPolicy] allows for a `map` artifact. A fresh
 * connection per request: only GET, no redirects, no cache, no cookies, no
 * Authorization, none of the page's headers; size-capped. Any failure returns
 * null and the caller answers 403, so the page keeps its offline drawing.
 * Runs on the WebView's IO thread (shouldInterceptRequest), never the main one.
 */
class ArtifactMapNet(private val artifactType: String, private val serverBaseUrl: String?) {

    fun intercept(request: WebResourceRequest?): WebResourceResponse? {
        val r = request ?: return null
        val f = ArtifactMapNetPolicy.decide(artifactType, r.method, r.url?.toString(), serverBaseUrl) ?: return null
        return try { fetch(f) } catch (e: Exception) { null }
    }

    private fun fetch(f: ArtifactMapNetPolicy.Fetch): WebResourceResponse? {
        val c = URL(f.url).openConnection() as HttpURLConnection
        try {
            c.requestMethod = "GET"
            c.instanceFollowRedirects = false
            c.useCaches = false
            c.connectTimeout = TIMEOUT_MS
            c.readTimeout = TIMEOUT_MS
            c.setRequestProperty("Accept", if (f.kind == ArtifactMapNetPolicy.Kind.TILE) "application/x-protobuf" else "*/*")
            val code = c.responseCode
            if (code == 204 && f.kind == ArtifactMapNetPolicy.Kind.TILE) return response(f, 204, "No Content", ByteArray(0))
            if (code != 200) return null
            if (c.contentLengthLong > f.kind.maxBytes) return null
            val bytes = c.inputStream.use { input ->
                val out = ByteArrayOutputStream()
                val buf = ByteArray(16 * 1024)
                while (true) {
                    val n = input.read(buf)
                    if (n < 0) break
                    if (out.size() + n > f.kind.maxBytes) return null
                    out.write(buf, 0, n)
                }
                out.toByteArray()
            }
            return response(f, 200, "OK", bytes)
        } finally {
            c.disconnect()
        }
    }

    private fun response(f: ArtifactMapNetPolicy.Fetch, status: Int, reason: String, body: ByteArray) = WebResourceResponse(
        f.kind.mime, f.kind.encoding, status, reason,
        // the page loads the library with crossorigin=anonymous + SRI: CORS must pass
        mapOf("Access-Control-Allow-Origin" to "*", "X-Content-Type-Options" to "nosniff", "Cache-Control" to "no-store"),
        ByteArrayInputStream(body),
    )

    private companion object { const val TIMEOUT_MS = 10_000 }
}
