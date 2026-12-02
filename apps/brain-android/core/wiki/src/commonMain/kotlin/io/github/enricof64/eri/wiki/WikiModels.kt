// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.wiki

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement

/** `GET /v1/wiki/status` (the 404 `wiki.disabled` means the feature flag is off on this server). */
@Serializable
data class WikiStatus(
    val enabled: Boolean = true,
    @SerialName("personal_space") val personalSpace: String = "",
    val spaces: List<String> = emptyList(),
    val templates: List<String> = emptyList(),
)

/** One wiki of `GET /v1/wiki/wikis` (`kind`: server, home, work-project, product, reference, custom). */
@Serializable
data class WikiInfo(
    val space: String,
    val slug: String,
    val title: String = "",
    val kind: String = "custom",
    val icon: String = "",
    val graph: String = "auto",
    @SerialName("project_id") val projectId: String? = null,
    val pages: Int = 0,
    val writable: Boolean = false,
) {
    /** The same wiki, as a stable key for caches and lists. */
    val key: String get() = "$space/$slug"
}

@Serializable
internal data class WikisBody(val wikis: List<WikiInfo> = emptyList())

/** A node of `GET /wikis/{space}/{slug}/tree`: a page (has an [id]) or a bare folder (`id` = null, only a [path]). */
@Serializable
data class TreeNode(
    val id: String? = null,
    val title: String = "",
    val path: String = "",
    val folder: Boolean = false,
    val order: Double? = null,
    @SerialName("page_path") val pagePath: String? = null,
    val type: String = "",
    val children: List<TreeNode> = emptyList(),
) {
    /** What an open/closed set is keyed by: the page id, else the folder path. */
    val key: String get() = id ?: path
}

@Serializable
internal data class TreeBody(val tree: List<TreeNode> = emptyList())

/**
 * A wiki page (`wikilib/service.py: public()`). The list routes leave [body] empty; `GET /page/{id}` fills it.
 * Reading is tolerant (unknown keys are ignored, absent ones take defaults) so an installed app survives a server that grows.
 */
@Serializable
data class WikiPage(
    val id: String,
    val space: String = "",
    val wiki: String = "",
    val path: String = "",
    val title: String = "",
    val rev: Long = 0,
    val created: Long = 0,
    val updated: Long = 0,
    val type: String = "",
    val status: String = "",
    @SerialName("project_id") val projectId: String? = null,
    val aliases: List<String> = emptyList(),
    val tags: List<String> = emptyList(),
    /** Front-matter properties: arbitrary JSON, shown read-only. */
    val props: Map<String, JsonElement> = emptyMap(),
    val size: Long = 0,
    val etag: String = "",
    val body: String = "",
)

@Serializable
internal data class PagesBody(val pages: List<WikiPage> = emptyList())

/** `GET /search?q=`: one hit. */
@Serializable
data class SearchHit(
    val id: String,
    val title: String = "",
    val space: String = "",
    val wiki: String = "",
    val path: String = "",
    val tags: List<String> = emptyList(),
    val score: Double = 0.0,
    val snippet: String = "",
)

@Serializable
internal data class HitsBody(val hits: List<SearchHit> = emptyList())

/** `GET /page/{id}/backlinks`: a page that links to this one. */
@Serializable
data class Backlink(
    val id: String,
    val title: String = "",
    val wiki: String = "",
    val space: String = "",
    val kind: String = "",
    val snippet: String = "",
)

@Serializable
internal data class BacklinksBody(val backlinks: List<Backlink> = emptyList())

/** `GET /page/{id}/outgoing`: a link of this page; [id] is null when it does not resolve (or the caller may not see it). */
@Serializable
data class OutgoingLink(
    val kind: String = "",
    @SerialName("target_text") val targetText: String = "",
    val anchor: String? = null,
    val id: String? = null,
    val title: String? = null,
    val resolved: Boolean = false,
)

@Serializable
internal data class OutgoingBody(val links: List<OutgoingLink> = emptyList())

/** `GET /page/{id}/render`: the body with the embeds expanded by the server (`![[page]]`), read-only. */
@Serializable
data class RenderedPage(val id: String = "", val title: String = "", val body: String = "")

/** `GET /projects/{pr_id}/summary`: the «Wiki · N» row of a project page. */
@Serializable
data class ProjectWikiSummary(@SerialName("project_id") val projectId: String = "", val pages: Int = 0)

/** The body of a 412: the page as the server has it now. */
@Serializable
internal data class StaleBody(val page: WikiPage? = null)

/** What the editor sends to `POST /pages` and `PUT /page/{id}`. Absent fields are left alone by the server. */
@Serializable
data class PageWrite(
    val title: String? = null,
    val body: String? = null,
    val space: String? = null,
    val wiki: String? = null,
    val parent: String? = null,
    val tags: List<String>? = null,
    /** A template of the wiki (`note`, `meeting`, ... or its own): the server fills the body, `{{title}}` included. */
    val template: String? = null,
    /** A bare folder of the wiki (its tree `path`) a new page goes in; [parent] wins when both are set. */
    val directory: String? = null,
    @SerialName("project_id") val projectId: String? = null,
)

/** What `POST /wikis` takes (the same fields as the web's «New wiki»). */
@Serializable
data class WikiCreate(
    val space: String,
    val slug: String,
    val title: String,
    val kind: String = "custom",
    @SerialName("project_id") val projectId: String? = null,
)

/** One of `GET /wikis/{space}/{slug}/templates`. */
@Serializable
data class WikiTemplate(val name: String, val builtin: Boolean = false)

@Serializable
internal data class TemplatesBody(val templates: List<WikiTemplate> = emptyList())

/** `POST /wikis/{space}/{slug}/assets`: where an uploaded picture was stored (under the wiki's `_assets/`). */
@Serializable
data class WikiUpload(val path: String, val type: String = "", val size: Long = 0, val name: String = "")
