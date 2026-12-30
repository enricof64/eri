// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

/**
 * How ERI Files shows a file INSIDE the app. "Open with" is a secondary action; no file is ever answered with a jump to another
 * app: [UNKNOWN] is a real screen (large icon, name, size, date, share).
 */
enum class PreviewKind {
    /** Server JPEG (`/preview`) or the original; HEIC and GIF come from the original through the platform decoder. */
    IMAGE,
    /** Drawn by the client from the content (the server answers 415 `client_render`). */
    PDF,
    TEXT,
    MARKDOWN,
    CODE,
    AUDIO,
    VIDEO,
    /** The server's read-only blocks (`X-Preview-Kind: office`, SPEC 993) drawn natively. */
    OFFICE,
    /** A listing of the entries of the archive (client side). */
    ARCHIVE,
    UNKNOWN,
}

object FileKinds {
    private val image = setOf("jpg", "jpeg", "png", "webp", "bmp", "gif", "heic", "heif", "avif", "tif", "tiff")
    private val text = setOf("txt", "log", "csv", "tsv", "ini", "conf", "cfg", "env", "rtf")
    private val markdown = setOf("md", "markdown")
    private val code = setOf(
        "json", "yaml", "yml", "toml", "xml", "html", "css", "js", "ts", "kt", "kts", "java", "py", "rs", "go", "c", "h", "cpp",
        "sh", "sql", "swift", "rb", "php",
    )
    private val audio = setOf("mp3", "m4a", "aac", "flac", "wav", "ogg", "opus")
    private val video = setOf("mp4", "m4v", "mov", "mkv", "webm", "avi", "3gp")
    private val office = setOf("docx", "xlsx", "pptx", "odt", "ods", "odp")
    private val archive = setOf("zip", "tar", "gz", "tgz", "7z", "rar")

    fun extension(name: String): String = name.substringAfterLast('.', "").lowercase()

    /** The kind from the file name (the server decides the same way) and, when the name says nothing, from the MIME type. */
    fun of(name: String, mime: String? = null): PreviewKind {
        val e = extension(name)
        return when {
            e in image -> PreviewKind.IMAGE
            e == "pdf" -> PreviewKind.PDF
            e in markdown -> PreviewKind.MARKDOWN
            e in text -> PreviewKind.TEXT
            e in code -> PreviewKind.CODE
            e in audio -> PreviewKind.AUDIO
            e in video -> PreviewKind.VIDEO
            e in office -> PreviewKind.OFFICE
            e in archive -> PreviewKind.ARCHIVE
            mime != null -> byMime(mime.lowercase())
            else -> PreviewKind.UNKNOWN
        }
    }

    private fun byMime(m: String): PreviewKind = when {
        m.startsWith("image/") -> PreviewKind.IMAGE
        m == "application/pdf" -> PreviewKind.PDF
        m == "text/markdown" -> PreviewKind.MARKDOWN
        m.startsWith("text/") -> PreviewKind.TEXT
        m.startsWith("audio/") -> PreviewKind.AUDIO
        m.startsWith("video/") -> PreviewKind.VIDEO
        m.startsWith("application/vnd.openxmlformats") || m.startsWith("application/vnd.oasis.opendocument") -> PreviewKind.OFFICE
        m == "application/zip" || m == "application/gzip" -> PreviewKind.ARCHIVE
        else -> PreviewKind.UNKNOWN
    }

    /** Kinds the server renders in `/preview` (so the client asks it); the others are read from `/content`. */
    fun serverRenders(k: PreviewKind): Boolean = k == PreviewKind.IMAGE || k == PreviewKind.TEXT || k == PreviewKind.MARKDOWN || k == PreviewKind.OFFICE

    /** Needs a LOCAL file (platform viewers): downloaded into the app cache first, with progress and a size cap. */
    fun needsLocalFile(k: PreviewKind): Boolean = k == PreviewKind.PDF || k == PreviewKind.AUDIO || k == PreviewKind.VIDEO || k == PreviewKind.ARCHIVE

    /** The files of a folder a viewer swipes through, in list order: folders and kinds without a preview of their own are skipped only for the swipe, never from the list. */
    fun swipeSet(entries: List<Entry>): List<Entry> = entries.filter { !it.item.isDir }
}

/** What the viewer is given for one file: decided here, drawn by the screen. */
sealed interface PreviewContent {
    data class ServerImage(val jpeg: ByteArray) : PreviewContent
    data class Text(val text: String, val markdown: Boolean, val truncated: Boolean) : PreviewContent
    /** The server's read-only Office blocks, as the JSON of SPEC 993 (`{format, truncated, blocks}`). */
    data class Office(val json: String, val truncated: Boolean) : PreviewContent
    /** Needs the original on disk: PDF, audio, video, archive, and an image the server could not render (HEIC, GIF). */
    data class LocalFile(val kind: PreviewKind) : PreviewContent
    /** No renderer: the screen shows the large icon with the metadata and the share action. */
    data object Unknown : PreviewContent
}

/** The page-for-page office preview (spec 1015): when to ask for it, and what counts as an answer. */
object OfficePdf {
    /** A PDF starts with `%PDF-`; anything else (an error page) is not drawn. */
    fun looksLikePdf(b: ByteArray): Boolean =
        b.size >= 5 && b[0] == '%'.code.toByte() && b[1] == 'P'.code.toByte() && b[2] == 'D'.code.toByte() && b[3] == 'F'.code.toByte() && b[4] == '-'.code.toByte()

    /**
     * The PDF of [item] when it is an office file and the server offers previews; null otherwise, and for every failure of the editor.
     * Only a broken connection or a sign-in problem propagates (as [FilesError]): the text preview would fail the same way.
     */
    suspend fun load(backend: FilesBackend, space: String, item: FileItem): ByteArray? {
        if (FileKinds.of(item.name) != PreviewKind.OFFICE || Capability.PREVIEW !in backend.capabilities) return null
        return try { backend.officePdf(space, item.id)?.takeIf { looksLikePdf(it) } } catch (e: FilesError.Unsupported) { null } catch (e: FilesError.ClientRender) { null }
    }
}

object PreviewLoader {
    /**
     * Picks the cheapest honest way to show [item]: the server's preview where it renders the kind, the original otherwise.
     * Never throws for "cannot render": that is [PreviewContent.LocalFile] or [PreviewContent.Unknown]. Real failures (network,
     * sign-in) propagate as [FilesError] so the screen can say so and offer a retry.
     */
    suspend fun load(backend: FilesBackend, space: String, item: FileItem): PreviewContent {
        val kind = FileKinds.of(item.name)
        if (kind == PreviewKind.UNKNOWN) return PreviewContent.Unknown
        if (!FileKinds.serverRenders(kind) || Capability.PREVIEW !in backend.capabilities) return PreviewContent.LocalFile(kind)
        return try {
            val p = backend.preview(space, item.id)
            when (p.kind) {
                "image" -> PreviewContent.ServerImage(p.bytes)
                "text", "markdown" -> PreviewContent.Text(p.bytes.decodeToString(), p.kind == "markdown", p.truncated)
                "office" -> PreviewContent.Office(p.bytes.decodeToString(), p.truncated)
                else -> PreviewContent.LocalFile(kind)
            }
        } catch (e: FilesError.ClientRender) {
            PreviewContent.LocalFile(kind)
        } catch (e: FilesError.Unsupported) {
            PreviewContent.LocalFile(kind)
        }
    }
}
