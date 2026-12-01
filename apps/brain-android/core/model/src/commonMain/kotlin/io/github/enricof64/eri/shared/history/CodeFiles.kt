// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.history

import kotlinx.serialization.Serializable

/**
 * SPEC §147: the read-only file browser of a project's local folder
 * (`/v1/code/projects/{id}/files`) and of an ERI Code session's workspace
 * (`/v1/code/sessions/{id}/files`). The server decides what is shown: `.git`
 * never, secrets listed as [CodeFileEntry.locked] and never served,
 * `.gitignore`d entries flagged [CodeFileEntry.ignored].
 */
@Serializable
data class CodeFileEntry(
    val name: String = "",
    /** Relative to the tree's root, `/`-separated. */
    val path: String = "",
    /** `dir` | `file`. */
    val kind: String = "file",
    val size: Long = 0,
    /** Epoch seconds. */
    val modified: Long = 0,
    val mime: String = "",
    val locked: Boolean = false,
    val ignored: Boolean = false,
    val link: Boolean = false,
) {
    val isDir: Boolean get() = kind == "dir"
}

@Serializable
data class CodeFileProject(val id: String = "", val name: String = "", val slug: String = "")

@Serializable
data class CodeFileList(
    /** Set for a project; null for a session. */
    val project: CodeFileProject? = null,
    /** The project's local folders (empty: it has none on the server). */
    val folders: List<String> = emptyList(),
    val folder: String? = null,
    val path: String = "",
    val entries: List<CodeFileEntry> = emptyList(),
    val truncated: Boolean = false,
) {
    /** A project with no local folder on the server. */
    val noFolder: Boolean get() = project != null && folders.isEmpty()
}

/** What the browser shows: a project's folder or a session's workspace. */
data class CodeFileSource(
    val kind: Kind,
    val id: String,
    /** A work space id (`ws_…`) for a session's plain links; ignored otherwise. */
    val space: String? = null,
    /** One of the project's [CodeFileList.folders]; null = the server's first. */
    val folder: String? = null,
) {
    enum class Kind { PROJECT, SESSION }
}

/** The pure rules of the browser (unit-tested): paths, breadcrumb, previews. */
object CodeFiles {
    /** The server's preview cap (CODE_BROWSE_PREVIEW_KB, default 1 MB). */
    const val PREVIEW_MAX: Long = 1024L * 1024L

    private val PROJECT_ID = Regex("^pr_[0-9A-HJKMNP-TV-Z]{26}$")
    private val SESSION_ID = Regex("^[0-9a-f]{6,64}$")
    private val SPACE_ID = Regex("^ws_[0-9A-HJKMNP-TV-Z]{26}$")
    private val INLINE_IMAGES = setOf("image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp")
    private val MARKDOWN = Regex("\\.(md|markdown|mdown)$", RegexOption.IGNORE_CASE)

    fun project(id: String, folder: String? = null): CodeFileSource? =
        if (PROJECT_ID.matches(id)) CodeFileSource(CodeFileSource.Kind.PROJECT, id, null, folder?.takeIf { it.isNotBlank() }) else null

    fun session(id: String, space: String? = null): CodeFileSource? =
        if (SESSION_ID.matches(id)) CodeFileSource(CodeFileSource.Kind.SESSION, id, space?.takeIf { SPACE_ID.matches(it) }) else null

    /** A relative path: no empty / `.` / `..` segments, no control chars; invalid → "". */
    fun normRel(raw: String): String {
        if (raw.length > 1000 || raw.any { it.code < 32 || it.code == 127 }) return ""
        val segs = raw.split('/').filter { it.isNotEmpty() && it != "." }
        return if (segs.any { it == ".." }) "" else segs.joinToString("/")
    }

    fun parent(path: String): String = normRel(path).substringBeforeLast('/', "")

    /** Breadcrumb `(name, path)` from the root labelled [rootName]. */
    fun crumbs(path: String, rootName: String): List<Pair<String, String>> {
        val out = mutableListOf(rootName to "")
        var acc = ""
        for (seg in normRel(path).split('/').filter { it.isNotEmpty() }) {
            acc = if (acc.isEmpty()) seg else "$acc/$seg"
            out += seg to acc
        }
        return out
    }

    /** Folders first, then by name (case-insensitive); malformed entries dropped. */
    fun sorted(entries: List<CodeFileEntry>): List<CodeFileEntry> =
        entries.filter { it.name.isNotEmpty() && normRel(it.path).isNotEmpty() }
            .sortedWith(compareBy<CodeFileEntry>({ !it.isDir }, { it.name.lowercase() }))

    enum class Preview { NONE, LOCKED, LARGE, IMAGE, MARKDOWN, TEXT }

    fun preview(e: CodeFileEntry): Preview = when {
        e.isDir -> Preview.NONE
        e.locked -> Preview.LOCKED
        e.size > PREVIEW_MAX -> Preview.LARGE
        e.mime.substringBefore(';').trim().lowercase() in INLINE_IMAGES -> Preview.IMAGE
        MARKDOWN.containsMatchIn(e.name) -> Preview.MARKDOWN
        else -> Preview.TEXT
    }

    /** The name a download gets: no path, no hidden name, at most 120 chars. */
    fun safeName(name: String): String {
        val n = name.substringAfterLast('/').replace(Regex("[^A-Za-z0-9._+-]+"), "_").trim('.', '_')
        return n.ifEmpty { "file" }.take(120)
    }

    fun size(n: Long): String = when {
        n < 1024 -> "$n B"
        n < 1024L * 1024 -> "${(n + 512) / 1024} KB"
        n < 1024L * 1024 * 1024 -> "${((n * 10) / (1024L * 1024)) / 10.0} MB"
        else -> "${((n * 100) / (1024L * 1024 * 1024)) / 100.0} GB"
    }
}
