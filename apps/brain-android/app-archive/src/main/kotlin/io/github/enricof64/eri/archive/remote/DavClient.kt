// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.remote

import io.github.enricof64.eri.archive.app.ArchiveEntry
import io.github.enricof64.eri.archive.app.BrowseProblem
import io.github.enricof64.eri.archive.app.BrowseRules
import io.github.enricof64.eri.archive.app.Listing
import io.ktor.client.HttpClient
import io.ktor.client.plugins.timeout
import io.ktor.client.request.HttpRequestBuilder
import io.ktor.client.request.header
import io.ktor.client.request.prepareRequest
import io.ktor.client.request.request
import io.ktor.client.request.setBody
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsBytes
import io.ktor.client.statement.bodyAsChannel
import io.ktor.http.ContentType
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpMethod
import io.ktor.http.HttpStatusCode
import io.ktor.http.content.OutgoingContent
import io.ktor.http.contentType
import io.ktor.utils.io.ByteReadChannel
import io.ktor.utils.io.jvm.javaio.toByteReadChannel
import io.ktor.utils.io.readAvailable
import kotlinx.coroutines.CancellationException
import java.io.InputStream
import java.io.OutputStream
import kotlin.io.encoding.Base64
import kotlin.io.encoding.ExperimentalEncodingApi

/**
 * A WebDAV place (spec 1000.6): the old file server of the house, or any server that speaks the protocol. One [HttpClient] that does NOT
 * follow redirects (a credential must not travel to a host the person never typed), and refuses plain http to a public address (the
 * client of `:core:network` with `lanOnlyCleartext`). The password is read from [password] for each call and never logged. Nothing is
 * replaced: an upload says `If-None-Match: *`, a move says `Overwrite: F`.
 */
@OptIn(ExperimentalEncodingApi::class)
class DavClient(private val http: HttpClient, private val baseUrl: String, private val user: String, private val password: () -> String) : RemoteSource {
    private val base = baseUrl.trimEnd('/')

    private fun HttpRequestBuilder.auth() {
        header(HttpHeaders.Authorization, "Basic " + Base64.encode("$user:${password()}".toByteArray(Charsets.UTF_8)))
    }

    private fun kindOf(s: HttpStatusCode): RemoteFailure.Kind? = when (s.value) {
        in 200..299 -> null
        401 -> RemoteFailure.Kind.AUTH
        403 -> RemoteFailure.Kind.DENIED
        404, 410 -> RemoteFailure.Kind.NOT_FOUND
        405, 409, 412 -> RemoteFailure.Kind.EXISTS
        413 -> RemoteFailure.Kind.TOO_LARGE
        423 -> RemoteFailure.Kind.LOCKED
        507 -> RemoteFailure.Kind.NO_SPACE
        in 300..399 -> RemoteFailure.Kind.MOVED
        else -> RemoteFailure.Kind.OTHER
    }

    private suspend fun <T> call(block: suspend () -> T): T = try {
        block()
    } catch (e: RemoteFailure) {
        throw e
    } catch (e: CancellationException) {
        throw e
    } catch (e: Exception) {
        // a refused cleartext address, a reset, a timeout, a certificate that does not match: the person sees «cannot reach it»
        throw RemoteFailure(RemoteFailure.Kind.UNREACHABLE, e)
    }

    private fun check(r: HttpResponse, vararg also: Int) {
        val k = kindOf(r.status)
        if (k != null && r.status.value !in also) throw RemoteFailure(k)
    }

    /** Whether the server answers as a WebDAV server to these credentials: `PROPFIND` on the root, depth 0. Throws [RemoteFailure]. */
    suspend fun probe() = call {
        val r = http.request(base + "/") {
            method = PROPFIND
            auth()
            header("Depth", "0")
            contentType(ContentType.Application.Xml)
            setBody(DavXml.PROPFIND_BODY)
        }
        // a server that is not WebDAV answers a plain page: anything but 207 is not a place we can use
        if (r.status.value != 207) { check(r); throw RemoteFailure(RemoteFailure.Kind.BAD_ANSWER) }
    }

    override suspend fun list(path: String): Listing {
        if (!BrowseRules.isPlain(path)) return Listing.Failed(BrowseProblem.OUTSIDE)
        return try {
            val entries = call {
                val r = http.request(DavUrl.join(base, path, folder = true)) {
                    method = PROPFIND
                    auth()
                    header("Depth", "1")
                    contentType(ContentType.Application.Xml)
                    setBody(DavXml.PROPFIND_BODY)
                }
                if (r.status.value != 207) { check(r); throw RemoteFailure(RemoteFailure.Kind.BAD_ANSWER) }
                DavXml.parse(r.bodyAsBytes(), base, path)
            }
            Listing.Ok(entries.map { ArchiveEntry(it.name, it.path, it.isFolder, it.size, it.modified, it.name.startsWith(".")) })
        } catch (f: RemoteFailure) {
            Listing.Failed(
                when (f.kind) {
                    RemoteFailure.Kind.AUTH -> BrowseProblem.AUTH
                    RemoteFailure.Kind.DENIED -> BrowseProblem.DENIED
                    RemoteFailure.Kind.NOT_FOUND -> BrowseProblem.NOT_FOUND
                    else -> BrowseProblem.UNREACHABLE
                },
            )
        }
    }

    override suspend fun download(path: String, size: Long, out: OutputStream, onProgress: (Float) -> Unit) = call {
        require(BrowseRules.isPlain(path)) { "path" }
        http.prepareRequest(DavUrl.join(base, path)) {
            method = HttpMethod.Get
            auth()
            // a long download is not a stuck request: only silence on the socket ends it
            timeout { requestTimeoutMillis = 24L * 3600 * 1000; socketTimeoutMillis = 60_000 }
        }.execute { r ->
            check(r)
            val ch: ByteReadChannel = r.bodyAsChannel()
            val buf = ByteArray(64 * 1024)
            var done = 0L
            onProgress(0f)
            while (true) {
                val n = ch.readAvailable(buf, 0, buf.size)
                if (n < 0) break
                if (n == 0) continue
                out.write(buf, 0, n)
                done += n
                if (size > 0) onProgress((done.toDouble() / size).toFloat().coerceIn(0f, 1f))
            }
            out.flush()
            // a short read is an error, never a silent short copy
            if (size > 0 && done != size) throw RemoteFailure(RemoteFailure.Kind.BAD_ANSWER)
            onProgress(1f)
        }
    }

    override suspend fun upload(path: String, size: Long, input: InputStream, onProgress: (Float) -> Unit) = call {
        require(BrowseRules.isPlain(path) && path.isNotEmpty()) { "path" }
        var sent = 0L
        val counting = object : InputStream() {
            override fun read(): Int = input.read().also { if (it >= 0) sent++ }
            override fun read(b: ByteArray, off: Int, len: Int): Int = input.read(b, off, len).also { if (it > 0) { sent += it; if (size > 0) onProgress((sent.toDouble() / size).toFloat().coerceIn(0f, 1f)) } }
        }
        val r = http.request(DavUrl.join(base, path)) {
            method = HttpMethod.Put
            auth()
            // never replace what is there
            header(HttpHeaders.IfNoneMatch, "*")
            timeout { requestTimeoutMillis = 24L * 3600 * 1000; socketTimeoutMillis = 60_000 }
            setBody(object : OutgoingContent.ReadChannelContent() {
                override val contentLength: Long = size
                override val contentType: ContentType = ContentType.Application.OctetStream
                override fun readFrom(): ByteReadChannel = counting.toByteReadChannel()
            })
        }
        check(r)
        onProgress(1f)
    }

    override suspend fun mkdir(path: String) = call {
        require(BrowseRules.isPlain(path) && path.isNotEmpty()) { "path" }
        val r = http.request(DavUrl.join(base, path, folder = true)) { method = MKCOL; auth() }
        check(r)
    }

    override suspend fun delete(path: String) = call {
        require(BrowseRules.isPlain(path) && path.isNotEmpty()) { "path" }
        val r = http.request(DavUrl.join(base, path)) { method = HttpMethod.Delete; auth() }
        check(r)
    }

    override suspend fun rename(from: String, to: String) = call {
        require(BrowseRules.isPlain(from) && from.isNotEmpty() && BrowseRules.isPlain(to) && to.isNotEmpty()) { "path" }
        val r = http.request(DavUrl.join(base, from)) {
            method = MOVE
            auth()
            header("Destination", DavUrl.join(base, to))
            // never replace what is there
            header("Overwrite", "F")
        }
        check(r)
    }

    private companion object {
        val PROPFIND = HttpMethod("PROPFIND")
        val MKCOL = HttpMethod("MKCOL")
        val MOVE = HttpMethod("MOVE")
    }
}
