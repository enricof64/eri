// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.wiki

import io.github.enricof64.eri.shared.net.brainHttpClient
import io.ktor.client.HttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.MockRequestHandleScope
import io.ktor.client.engine.mock.respond
import io.ktor.client.request.HttpRequestData
import io.ktor.client.request.HttpResponseData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf

const val PAGE_ID = "01JABCDEFGHJKMNPQRSTVWXYZ0"
const val OTHER_ID = "01JABCDEFGHJKMNPQRSTVWXYZ1"

val JSON_HEADERS = headersOf(HttpHeaders.ContentType, "application/json")

fun pageJson(id: String = PAGE_ID, title: String = "Disk replacement", rev: Long = 1, body: String = "Swap the disk, see [[Router]].") =
    """{"id":"$id","space":"personal:alice","wiki":"server","path":"disk.md","title":"$title","rev":$rev,"created":1,"updated":2,""" +
        """"type":"runbook","status":"","project_id":null,"graph":true,"order":null,"aliases":["HDD swap"],"tags":["ops"],""" +
        """"props":{"owner":"Alice","n":3},"size":${body.length},"etag":"\"$rev\"","body":${quoted(body)},"future_field":1}"""

private fun quoted(s: String) = "\"" + s.replace("\\", "\\\\").replace("\"", "\\\"").replace("\n", "\\n") + "\""

/** A wiki server in a lambda: every request is recorded; [handler] answers (default: a tiny happy path). */
class FakeWiki(private val handler: MockRequestHandleScope.(HttpRequestData) -> HttpResponseData = { happy(it) }) {
    val seen = mutableListOf<HttpRequestData>()
    var offline = false
    val http: HttpClient = brainHttpClient(MockEngine { req ->
        seen += req
        if (offline) error("unreachable") else handler(req)
    })

    fun api(token: String = "sbmcp_alice") = WikiApi("https://wiki.example", token, http)

    companion object {
        fun MockRequestHandleScope.happy(req: HttpRequestData): HttpResponseData {
            val p = req.url.encodedPath
            return when {
                p == "/v1/wiki/status" -> respond("""{"enabled":true,"personal_space":"personal:alice","spaces":["personal:alice"],"templates":["note"]}""", HttpStatusCode.OK, JSON_HEADERS)
                p == "/v1/wiki/wikis" -> respond("""{"wikis":[{"space":"personal:alice","slug":"server","title":"Server","kind":"server","icon":"","graph":"auto","project_id":null,"pages":2,"writable":true}]}""", HttpStatusCode.OK, JSON_HEADERS)
                p.endsWith("/tree") -> respond("""{"tree":[{"id":"$PAGE_ID","title":"Disk replacement","path":"disk","folder":false,"order":null,"page_path":"disk.md","type":"runbook","children":[]}]}""", HttpStatusCode.OK, JSON_HEADERS)
                p == "/v1/wiki/page/$PAGE_ID" && req.method.value == "GET" ->
                    if (req.headers[HttpHeaders.IfNoneMatch] == "\"1\"") respond("", HttpStatusCode.NotModified) else respond(pageJson(), HttpStatusCode.OK, JSON_HEADERS)
                p == "/v1/wiki/page/$PAGE_ID/outgoing" -> respond("""{"links":[{"kind":"wikilink","target_text":"Router","anchor":null,"id":"$OTHER_ID","title":"Router","resolved":true},{"kind":"wikilink","target_text":"Nope","anchor":null,"id":null,"title":null,"resolved":false}]}""", HttpStatusCode.OK, JSON_HEADERS)
                p == "/v1/wiki/page/$PAGE_ID/backlinks" -> respond("""{"backlinks":[{"id":"$OTHER_ID","title":"Router","wiki":"server","space":"personal:alice","kind":"wikilink","snippet":"see [[Disk replacement]]"}]}""", HttpStatusCode.OK, JSON_HEADERS)
                p == "/v1/wiki/search" -> respond("""{"hits":[{"id":"$PAGE_ID","title":"Disk replacement","space":"personal:alice","wiki":"server","path":"disk.md","tags":["ops"],"score":7.5,"snippet":"Swap the disk"}]}""", HttpStatusCode.OK, JSON_HEADERS)
                else -> respond("""{"error":{"code":"wiki.not_found","message":"page not found"}}""", HttpStatusCode.NotFound, JSON_HEADERS)
            }
        }
    }
}
