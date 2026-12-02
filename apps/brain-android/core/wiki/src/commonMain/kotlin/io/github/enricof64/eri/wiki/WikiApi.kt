// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.wiki

import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.model.ApiErrorBody
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.normalizeServerUrl
import io.ktor.client.HttpClient
import io.ktor.client.request.HttpRequestBuilder
import io.ktor.client.request.bearerAuth
import io.ktor.client.request.delete
import io.ktor.client.request.get
import io.ktor.client.request.header
import io.ktor.client.request.parameter
import io.ktor.client.request.post
import io.ktor.client.request.put
import io.ktor.client.request.setBody
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsText
import io.ktor.client.statement.readRawBytes
import io.ktor.http.ContentType
import io.ktor.http.HttpHeaders
import io.ktor.http.contentType
import io.ktor.http.encodeURLPathPart
import io.ktor.http.isSuccess
import kotlinx.coroutines.CancellationException
import kotlinx.serialization.KSerializer

/** 404 `wiki.disabled`: the wiki feature flag is off on this server, so the app hides its Wiki section. */
const val WIKI_DISABLED = "wiki.disabled"

/**
 * 412 `wiki.stale` on a page write: someone changed the page since it was read. [current] is the server's version
 * (the body of the 412 carries it under `page`); nothing was overwritten.
 */
class WikiStaleException(val current: WikiPage?) :
    BrainApiException(412, "wiki.stale", "the page changed on the server meanwhile")


/**
 * The wiki of ONE profile (SPEC §806): the `/v1/wiki` routes on the same host and `sbmcp_` token as every other app route.
 * Errors are [BrainApiException] (`isNetwork` = unreachable; `code` = the server's `wiki.*` code, mapped to text by
 * [WikiErrors]); a stale write is a [WikiStaleException].
 */
class WikiApi(
    serverUrl: String,
    private val token: String,
    private val http: HttpClient,
) {
    val baseUrl: String = normalizeServerUrl(serverUrl)

    /** Is the wiki on? Throws a [BrainApiException] with code [WIKI_DISABLED] when it is not. */
    suspend fun status(): WikiStatus = get("/status", WikiStatus.serializer())

    suspend fun wikis(): List<WikiInfo> = get("/wikis", WikisBody.serializer()).wikis

    /** Creates a wiki (`POST /wikis`); a taken slug is 409 `wiki.exists`, a space you cannot write is 403/404. */
    suspend fun createWiki(w: WikiCreate): WikiInfo = decode(call {
        http.post("$baseUrl$BASE/wikis") {
            auth()
            contentType(ContentType.Application.Json)
            setBody(BrainJson.encodeToString(WikiCreate.serializer(), w))
        }
    }, WikiInfo.serializer())

    /** The page templates of one wiki (the built-in ones and its own). */
    suspend fun templates(space: String, slug: String): List<WikiTemplate> =
        get("/wikis/${seg(space)}/${seg(slug)}/templates", TemplatesBody.serializer()).templates

    suspend fun tree(space: String, slug: String): List<TreeNode> =
        get("/wikis/${seg(space)}/${seg(slug)}/tree", TreeBody.serializer()).tree

    /** Pages without their body. [project] = the pages linked to a project (`pr_…`) that the caller may read. */
    suspend fun pages(space: String? = null, wiki: String? = null, project: String? = null): List<WikiPage> =
        get("/pages", PagesBody.serializer()) {
            space?.let { parameter("space", it) }
            wiki?.let { parameter("wiki", it) }
            project?.let { parameter("project", it) }
        }.pages

    /** A page with its body. With [ifNoneMatch] (the cached etag) null means «unchanged» (304). */
    suspend fun page(id: String, ifNoneMatch: String? = null): WikiPage? {
        val resp = call(allow304 = true) {
            http.get("$baseUrl$BASE/page/${seg(id)}") {
                auth()
                ifNoneMatch?.takeIf { it.isNotBlank() }?.let { header(HttpHeaders.IfNoneMatch, quote(it)) }
            }
        }
        if (resp.status.value == 304) return null
        return decode(resp, WikiPage.serializer())
    }

    suspend fun create(write: PageWrite): WikiPage = decode(call {
        http.post("$baseUrl$BASE/pages") { auth(); json(write) }
    }, WikiPage.serializer())

    /** Saves with `If-Match: "<rev>"` (the rev the edit started from); a stale rev is a [WikiStaleException]. */
    suspend fun update(id: String, write: PageWrite, rev: Long): WikiPage = decode(call {
        http.put("$baseUrl$BASE/page/${seg(id)}") {
            auth()
            header(HttpHeaders.IfMatch, "\"$rev\"")
            json(write)
        }
    }, WikiPage.serializer())

    suspend fun delete(id: String) {
        call { http.delete("$baseUrl$BASE/page/${seg(id)}") { auth() } }
    }

    suspend fun backlinks(id: String): List<Backlink> = get("/page/${seg(id)}/backlinks", BacklinksBody.serializer()).backlinks

    suspend fun outgoing(id: String): List<OutgoingLink> = get("/page/${seg(id)}/outgoing", OutgoingBody.serializer()).links

    suspend fun render(id: String): RenderedPage = get("/page/${seg(id)}/render", RenderedPage.serializer())

    suspend fun search(q: String, space: String? = null, wiki: String? = null, project: String? = null, limit: Int = 30): List<SearchHit> =
        get("/search", HitsBody.serializer()) {
            parameter("q", q)
            space?.let { parameter("space", it) }
            wiki?.let { parameter("wiki", it) }
            project?.let { parameter("project", it) }
            parameter("limit", limit)
        }.hits

    /**
     * One file of a wiki's `_assets/` folder (`GET /wikis/{space}/{slug}/assets/{path}`; the page's `../_assets/x.png` is path `x.png`).
     * Returns the bytes; a missing or forbidden file is a [BrainApiException] (404 for both, by design).
     */
    suspend fun asset(space: String, slug: String, path: String): ByteArray {
        val resp = call { http.get("$baseUrl$BASE/wikis/${seg(space)}/${seg(slug)}/assets/${path.split('/').joinToString("/") { seg(it) }}") { auth() } }
        return resp.readRawBytes()
    }

    /**
     * Adds a picture to the wiki's `_assets/` (at most 10 MiB; the server judges the bytes, not the name, and answers 415 for anything but
     * png, jpeg, gif and webp). The answer's [WikiUpload.path] goes into the page as `../_assets/<path>` (see `MdEdit.assetRef`).
     */
    suspend fun uploadAsset(space: String, slug: String, bytes: ByteArray, filename: String, mime: String): WikiUpload = decode(call {
        http.post("$baseUrl$BASE/wikis/${seg(space)}/${seg(slug)}/assets") {
            auth()
            parameter("filename", filename)
            contentType(runCatching { ContentType.parse(mime) }.getOrDefault(ContentType.Application.OctetStream))
            setBody(bytes)
        }
    }, WikiUpload.serializer())

    /** The «Wiki · N» of a project page: counts only what the caller may read. */
    suspend fun projectSummary(projectId: String): ProjectWikiSummary =
        get("/projects/${seg(projectId)}/summary", ProjectWikiSummary.serializer())

    // ── plumbing ─────────────────────────────────────────────────────────────
    private fun seg(s: String) = s.encodeURLPathPart()

    private fun quote(etag: String): String = if (etag.startsWith("\"") || etag.startsWith("W/")) etag else "\"$etag\""

    private fun HttpRequestBuilder.auth() = bearerAuth(token)

    private fun HttpRequestBuilder.json(write: PageWrite) {
        contentType(ContentType.Application.Json)
        setBody(BrainJson.encodeToString(PageWrite.serializer(), write))
    }

    private suspend fun <T> get(path: String, ser: KSerializer<T>, block: HttpRequestBuilder.() -> Unit = {}): T =
        decode(call { http.get("$baseUrl$BASE$path") { auth(); block() } }, ser)

    private suspend fun call(allow304: Boolean = false, block: suspend () -> HttpResponse): HttpResponse {
        val resp = try {
            block()
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            throw BrainApiException(0, "network", e.message ?: e::class.simpleName ?: "network error", e)
        }
        if (resp.status.isSuccess() || (allow304 && resp.status.value == 304)) return resp
        val text = runCatching { resp.bodyAsText() }.getOrDefault("")
        if (resp.status.value == 412) {
            throw WikiStaleException(runCatching { BrainJson.decodeFromString(StaleBody.serializer(), text).page }.getOrNull())
        }
        val detail = runCatching { BrainJson.decodeFromString(ApiErrorBody.serializer(), text).error }.getOrNull()
        throw BrainApiException(
            status = resp.status.value,
            code = detail?.code ?: "http_${resp.status.value}",
            message = detail?.message ?: text.take(200).ifBlank { resp.status.description },
        )
    }

    private suspend fun <T> decode(resp: HttpResponse, ser: KSerializer<T>): T {
        val text = resp.bodyAsText()
        return try {
            BrainJson.decodeFromString(ser, text)
        } catch (e: Exception) {
            throw BrainApiException(resp.status.value, "decode", "Unexpected response format: ${e.message}", e)
        }
    }

    private companion object {
        const val BASE = "/v1/wiki"
    }
}

/** The wiki client of EXACTLY [profileId] (its server, its current token). */
suspend fun BrainRepository.wikiFor(profileId: String): WikiApi = clientFor(profileId, ::WikiApi)
