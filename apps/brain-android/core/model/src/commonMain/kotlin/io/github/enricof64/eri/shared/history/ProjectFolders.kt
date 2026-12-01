// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.history

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.doubleOrNull

// Project folders (SPEC §21): a chat project linked to folders of optional
// providers — Nextcloud, and read-only server folders (`local`, §21.10) for
// their allowed owner. Every field the server may omit has a default.

/** A folder linked to a project: `path` is relative to the account the project uses (§21.2). */
@Serializable
data class KnowledgeFolder(
    val provider: String = PROVIDER_NEXTCLOUD,
    val path: String,
) {
    /** Last path segment, or "/" for the root. */
    val name: String get() = path.trimEnd('/').substringAfterLast('/').ifEmpty { "/" }
    val isLocal: Boolean get() = provider == PROVIDER_LOCAL

    companion object {
        const val PROVIDER_NEXTCLOUD = "nextcloud"
        /** Read-only server folders (SPEC §21.10). */
        const val PROVIDER_LOCAL = "local"
    }
}

/** Answers can be saved only into a Nextcloud folder: is there one? */
fun List<KnowledgeFolder>.hasNextcloud(): Boolean = any { it.provider == KnowledgeFolder.PROVIDER_NEXTCLOUD }

/**
 * Where folder files are served (SPEC §21.3, §21.11): a project's folders, or
 * a conversation's — its project's merged with its own.
 */
data class FolderScope(val kind: Kind, val id: String) {
    enum class Kind { PROJECT, CONVERSATION }

    /** `/v1/history/projects/{id}` or `/v1/history/conversations/{id}`, before URL encoding of [id]. */
    val collection: String get() = if (kind == Kind.CONVERSATION) "conversations" else "projects"

    companion object {
        fun project(id: String) = FolderScope(Kind.PROJECT, id)
        fun conversation(id: String) = FolderScope(Kind.CONVERSATION, id)
    }
}

/** A folder a chat works with, and where it comes from (SPEC §21.11). */
data class ChatFolder(val folder: KnowledgeFolder, val fromProject: Boolean)

/**
 * The folders a chat works with: its project's first, then its own,
 * deduplicated (same provider and path). A system project brings none.
 */
fun chatFolders(project: HistoryProject?, own: List<KnowledgeFolder>): List<ChatFolder> {
    val seen = mutableSetOf<Pair<String, String>>()
    val out = mutableListOf<ChatFolder>()
    val fromProject = if (project == null || project.system) emptyList() else project.knowledgeFolders
    for ((list, fp) in listOf(fromProject to true, own to false)) {
        for (f in list) {
            val k = f.provider to FolderPicker.normalize(f.path).lowercase()
            if (seen.add(k)) out += ChatFolder(f.copy(path = FolderPicker.normalize(f.path)), fp)
        }
    }
    return out
}

/** A source the folder picker can browse for this owner (`providers` of `GET /folders`). */
@Serializable
data class FolderProvider(val id: String = KnowledgeFolder.PROVIDER_NEXTCLOUD, val configured: Boolean = false)

/** Whether the Second Brain has the file's text (SPEC §21.9). */
@Serializable
data class FileIndex(
    /** `indexed` | `stale` | `not_indexed`. */
    val status: String = NOT_INDEXED,
    @SerialName("indexed_at") val indexedAt: String? = null,
) {
    /** `YYYY-MM-DD` of the indexing, or null. */
    val day: String? get() = indexedAt?.take(10)?.takeIf { it.length == 10 }

    companion object {
        const val INDEXED = "indexed"
        const val STALE = "stale"
        const val NOT_INDEXED = "not_indexed"
    }
}

/** A file the answer used (retrieved excerpt or a file read with `project_files`), shown as a chip. */
@Serializable
data class Citation(
    val title: String = "",
    val path: String = "",
    val link: String? = null,
    val provider: String = KnowledgeFolder.PROVIDER_NEXTCLOUD,
) {
    /** What the chip shows: the title, else the file name. */
    val label: String get() = title.ifBlank { path.trimEnd('/').substringAfterLast('/') }.ifBlank { path }
}

@Serializable
data class FolderItem(val name: String = "", val path: String)

/** `GET /v1/history/folders` — the folder picker. */
@Serializable
data class FolderListing(
    val provider: String = KnowledgeFolder.PROVIDER_NEXTCLOUD,
    /** false = the owner has no connector: the field is hidden. */
    val configured: Boolean = false,
    val owner: String? = null,
    val path: String = "/",
    /** null at the root. */
    val parent: String? = null,
    val folders: List<FolderItem> = emptyList(),
    val providers: List<FolderProvider> = emptyList(),
)

@Serializable
data class ProjectFolderRef(
    val index: Int = 0,
    val provider: String = KnowledgeFolder.PROVIDER_NEXTCLOUD,
    val path: String = "",
    /** `project` | `conversation` on a conversation's files (SPEC §21.11); null on a project's. */
    val origin: String? = null,
)

@Serializable
data class ProjectFileEntry(
    val name: String = "",
    val path: String,
    @SerialName("is_dir") val isDir: Boolean = false,
    val size: Long? = null,
    val mime: String? = null,
    /** Epoch seconds or an ISO string, depending on the provider. */
    val modified: JsonElement? = null,
    val link: String? = null,
    /** Nextcloud files only; null for folders, server files or an older server. */
    val index: FileIndex? = null,
) {
    /** Modification time in epoch seconds when the server sent a number. */
    val modifiedEpoch: Double? get() = (modified as? JsonPrimitive)?.takeIf { !it.isString }?.doubleOrNull
}

/** `GET /v1/history/projects/{id}/files`. */
@Serializable
data class ProjectFiles(
    val configured: Boolean = false,
    val folders: List<ProjectFolderRef> = emptyList(),
    val folder: Int = 0,
    val path: String = "",
    val entries: List<ProjectFileEntry> = emptyList(),
    val provider: String = KnowledgeFolder.PROVIDER_NEXTCLOUD,
)

/** `GET /v1/history/projects/{id}/files/preview`. */
@Serializable
data class FilePreview(
    val name: String = "",
    val path: String = "",
    val mime: String? = null,
    val size: Long? = null,
    /** `text` | `pdf` | `image` | `other`. */
    val kind: String = "other",
    val text: String? = null,
    val truncated: Boolean = false,
    val link: String? = null,
    val provider: String = KnowledgeFolder.PROVIDER_NEXTCLOUD,
    /** `rag` = the text the Second Brain indexed (OCR included), `live` = extracted now. */
    @SerialName("text_source") val textSource: String? = null,
    val index: FileIndex? = null,
)

@Serializable
data class ReindexSkipped(val name: String = "", val reason: String = "")

/** `GET`/`POST /v1/history/projects/{id}/reindex`. */
@Serializable
data class ReindexStatus(
    /** `idle` | `running` | `done` | `error`. */
    val status: String = IDLE,
    @SerialName("started_at") val startedAt: Double? = null,
    @SerialName("finished_at") val finishedAt: Double? = null,
    val files: Int? = null,
    val queued: Int? = null,
    val unchanged: Int? = null,
    val skipped: List<ReindexSkipped> = emptyList(),
    val error: String? = null,
    @SerialName("retry_after") val retryAfter: Double? = null,
) {
    val running: Boolean get() = status == RUNNING

    companion object {
        const val IDLE = "idle"
        const val RUNNING = "running"
    }
}

@Serializable
data class SaveToProjectRequest(
    /** Index of the project folder; null = the first one. */
    val folder: Int? = null,
    val filename: String? = null,
    @SerialName("dry_run") val dryRun: Boolean = false,
)

/** Answer of `…/save-to-project`: with `dry_run` what would be written, otherwise what was. */
@Serializable
data class SaveToProjectResult(
    val folder: String = "",
    val filename: String = "",
    val exists: Boolean = false,
    val saved: Boolean = false,
    val link: String? = null,
)

/**
 * State of the folder picker of the project settings (SPEC §21.7): pure, so it
 * is unit-tested without Android. The view model asks the server for the
 * listing of [FolderPickerState.path] (or the search [FolderPickerState.query])
 * and feeds the answer to [FolderPicker.loaded]; an answer for a path or query
 * that is no longer the current one is ignored.
 */
data class FolderPickerState(
    /** Whose account: the project owner (null = the caller). */
    val owner: String? = null,
    /** null = not known yet; false = no provider for this owner (field hidden). */
    val configured: Boolean? = null,
    val path: String = "/",
    val parent: String? = null,
    val folders: List<FolderItem> = emptyList(),
    val query: String = "",
    val loading: Boolean = false,
    val error: String? = null,
    /** The project's folders being edited. */
    val selected: List<KnowledgeFolder> = emptyList(),
    /** The source being browsed, and those this owner can pick from (configured). */
    val provider: String = KnowledgeFolder.PROVIDER_NEXTCLOUD,
    val providers: List<String> = listOf(KnowledgeFolder.PROVIDER_NEXTCLOUD),
    /** Every source the server offers, configured or not: a Nextcloud that is not connected is shown with how to connect it. */
    val known: List<String> = listOf(KnowledgeFolder.PROVIDER_NEXTCLOUD),
    /** Still free to move to the first configured source by itself (until the user picks one). */
    val auto: Boolean = true,
) {
    /** The tabs of the picker: (source, configured). */
    val tabs: List<Pair<String, Boolean>> get() = (known.ifEmpty { providers }).map { it to (it in providers) }

    val searching: Boolean get() = query.isNotBlank()
    val full: Boolean get() = selected.size >= FolderPicker.MAX
    fun isSelected(path: String): Boolean =
        selected.any { it.provider == provider && FolderPicker.normalize(it.path) == FolderPicker.normalize(path) }
}

object FolderPicker {
    /** Folders per project (server: `PROJECT_FOLDERS_MAX`). */
    const val MAX = 5

    /** `/A/B` form: one leading slash, no empty, `.` or `..` segments. */
    fun normalize(path: String?): String {
        val segs = (path ?: "").replace('\\', '/').split('/').map { it.trim() }
            .filter { it.isNotEmpty() && it != "." && it != ".." }
        return "/" + segs.joinToString("/")
    }

    /** Parent path, null at the root. */
    fun parentOf(path: String): String? {
        val p = normalize(path)
        if (p == "/") return null
        return normalize(p.substringBeforeLast('/'))
    }

    /** Root to [path]: `[("/", "/"), ("Work", "/Work"), ("Client", "/Work/Client")]`. */
    fun breadcrumbs(path: String): List<Pair<String, String>> {
        val segs = normalize(path).split('/').filter { it.isNotEmpty() }
        return listOf("/" to "/") + segs.indices.map { i -> segs[i] to "/" + segs.subList(0, i + 1).joinToString("/") }
    }

    fun start(owner: String?, selected: List<KnowledgeFolder>): FolderPickerState =
        FolderPickerState(owner = owner, selected = selected.distinctBy { it.provider to normalize(it.path) }.take(MAX), loading = true)

    /** Browse another source from its root (also a not configured one: it says how to connect it); unknown ones are ignored. */
    fun switchProvider(s: FolderPickerState, provider: String, auto: Boolean = false): FolderPickerState =
        if (provider == s.provider || (provider !in s.providers && provider !in s.known)) s
        else s.copy(provider = provider, path = "/", parent = null, query = "", folders = emptyList(), loading = true, error = null,
            configured = null, auto = auto)

    /** After a listing: the source to move to by itself, or null (see [FolderPickerState.auto]). */
    fun autoProvider(s: FolderPickerState): String? =
        if (!s.auto || s.loading || s.provider in s.providers) null else s.providers.firstOrNull()

    fun browse(s: FolderPickerState, path: String): FolderPickerState =
        s.copy(path = normalize(path), query = "", loading = true, error = null)

    /** One level up; unchanged at the root. */
    fun up(s: FolderPickerState): FolderPickerState = parentOf(s.path)?.let { browse(s, it) } ?: s

    fun search(s: FolderPickerState, query: String): FolderPickerState =
        s.copy(query = query, loading = true, error = null)

    /** A listing arrived for ([path], [query]); dropped if the user moved on meanwhile. */
    fun loaded(s: FolderPickerState, path: String, query: String, listing: FolderListing): FolderPickerState {
        if (normalize(path) != s.path || query.trim() != s.query.trim() || listing.provider != s.provider) return s
        val valid = listing.providers.filter { it.id == KnowledgeFolder.PROVIDER_NEXTCLOUD || it.id == KnowledgeFolder.PROVIDER_LOCAL }
        val providers = if (valid.isEmpty()) s.providers else valid.filter { it.configured }.map { it.id }
        return s.copy(
            providers = providers,
            known = valid.map { it.id }.ifEmpty { s.known },
            // of the source being browsed
            configured = listing.configured,
            parent = if (s.searching) s.parent else listing.parent?.let { normalize(it) } ?: parentOf(s.path),
            folders = listing.folders.sortedBy { it.name.lowercase() },
            loading = false,
            error = null,
        )
    }

    fun failed(s: FolderPickerState, path: String, query: String, message: String): FolderPickerState {
        if (normalize(path) != s.path || query.trim() != s.query.trim()) return s
        return s.copy(loading = false, error = message, folders = emptyList())
    }

    /** Adds [path] (or the current folder) unless already there or the list is full. */
    fun choose(s: FolderPickerState, path: String = s.path): FolderPickerState {
        val p = normalize(path)
        if (s.isSelected(p) || s.full || (s.provider == KnowledgeFolder.PROVIDER_LOCAL && p == "/")) return s
        return s.copy(selected = s.selected + KnowledgeFolder(s.provider, p))
    }

    /** Removes [path] of the source being browsed. */
    fun remove(s: FolderPickerState, path: String): FolderPickerState = remove(s, KnowledgeFolder(s.provider, path))

        fun remove(s: FolderPickerState, folder: KnowledgeFolder): FolderPickerState =
        s.copy(selected = s.selected.filterNot { it.provider == folder.provider && normalize(it.path) == normalize(folder.path) })
}
