// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import io.github.enricof64.eri.files.FileItem
import io.github.enricof64.eri.files.FileKinds
import io.github.enricof64.eri.files.FilesError
import io.github.enricof64.eri.files.PreviewKind
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/** What the person is told above a preview that comes from the phone's own copy. */
internal enum class CopyNotice {
    /** Nothing: a copy of the last known revision, drawn exactly like the server's. */
    NONE,
    /** "Copy saved on this phone": the server could not be asked, or only a reduced view of the file is drawn. */
    SAVED,
    /** "Saved version, it may not be up to date": the copy is of an older revision than the one the app last knew. */
    MAYBE_OLD,
}

/** A preview drawn from a local copy. */
internal sealed interface LocalPreview {
    val notice: CopyNotice
    data class Text(val text: String, val markdown: Boolean, val truncated: Boolean, override val notice: CopyNotice) : LocalPreview
    data class Doc(val doc: OfficeDoc, override val notice: CopyNotice) : LocalPreview
    /** Drawn by the host from the file itself (a picture, a PDF); an office file the app cannot read lands on the details card with [handle]. */
    data class File(val kind: PreviewKind, val handle: String, override val notice: CopyNotice) : LocalPreview
}

/**
 * Local copy first, server second. Order of [resolve]:
 *  1. A copy of the revision the app last knew is shown at once, with no request: it was verified against the server's hash when it
 *     was downloaded, and on a slow or absent connection nobody waits for a timeout to see a file that is already here.
 *  2. Otherwise the server is asked (it may hold a newer revision, or the person has no copy). An answer wins.
 *  3. When the server cannot be reached, any copy is better than an error: an older revision is shown with a notice.
 *  4. With no copy at all the error is the one the person always got.
 * A file opened from the server is also kept on the phone (up to [KEEP_MAX_BYTES]) so the next open works offline and counts as a use.
 */
internal object OfflinePreview {
    /** The kinds the server renders: the ones that used to have no local fallback. */
    private val KINDS = setOf(PreviewKind.IMAGE, PreviewKind.TEXT, PreviewKind.MARKDOWN, PreviewKind.OFFICE)
    const val TEXT_MAX_BYTES = 2 * 1024 * 1024
    const val DOCX_XML_MAX_BYTES = 16 * 1024 * 1024
    const val KEEP_MAX_BYTES = 20L * 1024 * 1024

    /** A failure of the connection (or a server that is down), as opposed to an answer: sign-in and the like keep their own message. */
    fun isNetworkFailure(e: Throwable): Boolean =
        e is FilesError.Unreachable || e is FilesError.Timeout || e is FilesError.Server || e is FilesError.Busy

    suspend fun <T> resolve(
        local: LocalFileHost, space: String, item: FileItem,
        remote: suspend () -> T, show: (LocalPreview) -> T, keep: () -> Unit = {},
    ): T {
        val kind = FileKinds.of(item.name)
        if (kind !in KINDS) return remote()
        val office = kind == PreviewKind.OFFICE
        val (copy, pdf) = withContext(Dispatchers.Default) {
            runCatching { local.cachedCopy(space, item) }.getOrNull() to (if (office) runCatching { local.cachedPreviewPdf(space, item) }.getOrNull() else null)
        }
        // 1. the last known revision is here
        if (office) {
            if (pdf != null && pdf.fresh) return show(LocalPreview.File(PreviewKind.PDF, pdf.handle, CopyNotice.NONE))
        } else if (copy != null && copy.fresh) {
            build(local, kind, item, copy, CopyNotice.NONE)?.let { return show(it) }
        }
        // 2. the server
        val answer = try {
            remote()
        } catch (e: FilesError) {
            if (!isNetworkFailure(e)) throw e
            // 3. any copy is better than "offline"
            val fallback = withContext(Dispatchers.Default) {
                val old = { c: CachedCopy -> if (c.fresh) CopyNotice.SAVED else CopyNotice.MAYBE_OLD }
                pdf?.let { LocalPreview.File(PreviewKind.PDF, it.handle, old(it)) }
                    ?: copy?.let { runCatching { build(local, kind, item, it, old(it)) }.getOrNull() }
            }
            // 4. nothing on the phone: the error as before
            return show(fallback ?: throw e)
        }
        if (copy?.fresh != true && item.size in 1..KEEP_MAX_BYTES) keep()
        return answer
    }

    private fun build(local: LocalFileHost, kind: PreviewKind, item: FileItem, copy: CachedCopy, notice: CopyNotice): LocalPreview? = when (kind) {
        PreviewKind.TEXT, PreviewKind.MARKDOWN ->
            local.readLocal(copy.handle, TEXT_MAX_BYTES)?.let { LocalPreview.Text(it.decodeToString(), kind == PreviewKind.MARKDOWN, false, notice) }
        PreviewKind.IMAGE -> if (local.canShow(PreviewKind.IMAGE)) LocalPreview.File(PreviewKind.IMAGE, copy.handle, notice) else null
        PreviewKind.OFFICE -> {
            // a Word file: its text at least (the rest needs the editor or the server's page-for-page preview); other formats: the details card with the copy
            val xml = if (FileKinds.extension(item.name) == "docx") local.readZipEntry(copy.handle, "word/document.xml", DOCX_XML_MAX_BYTES) else null
            val doc = xml?.let { DocxText.parse(it.decodeToString()) }?.takeIf { it.blocks.isNotEmpty() }
            val n = if (notice == CopyNotice.NONE) CopyNotice.SAVED else notice
            if (doc != null) LocalPreview.Doc(doc, n) else LocalPreview.File(PreviewKind.OFFICE, copy.handle, n)
        }
        else -> null
    }
}

/** The text of a Word file read from its `word/document.xml`: headings, list items and paragraphs, in order. Never throws. */
internal object DocxText {
    private const val MAX_BLOCKS = 3000
    private val paragraph = Regex("<w:p(?:\\s[^>]*)?>(.*?)</w:p>", RegexOption.DOT_MATCHES_ALL)
    private val piece = Regex("<w:t(?:\\s[^>]*)?>([^<]*)</w:t>|<w:tab\\s*/>|<w:br\\s*/>")
    private val style = Regex("<w:pStyle\\s+w:val=\"([^\"]*)\"")

    fun parse(xml: String): OfficeDoc {
        val blocks = ArrayList<OfficeBlock>()
        var truncated = false
        for (p in paragraph.findAll(xml)) {
            if (blocks.size >= MAX_BLOCKS) { truncated = true; break }
            val body = p.groupValues[1]
            val text = buildString {
                for (m in piece.findAll(body)) when {
                    m.value.startsWith("<w:tab") -> append('\t')
                    m.value.startsWith("<w:br") -> append('\n')
                    else -> append(unescape(m.groupValues[1]))
                }
            }.trim()
            if (text.isEmpty()) continue
            val s = style.find(body)?.groupValues?.get(1).orEmpty()
            blocks += when {
                s.equals("Title", true) || s.equals("Titolo", true) -> OfficeBlock.Heading(1, text)
                s.startsWith("Heading", true) || s.startsWith("Titolo", true) -> OfficeBlock.Heading(s.filter { it.isDigit() }.toIntOrNull()?.coerceIn(1, 6) ?: 2, text)
                "<w:numPr>" in body -> OfficeBlock.Item(text)
                else -> OfficeBlock.Para(text)
            }
        }
        return OfficeDoc("docx", truncated, blocks)
    }

    private fun unescape(s: String): String =
        if ('&' !in s) s else s.replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", "\"").replace("&apos;", "'").replace("&amp;", "&")
}

/**
 * How long an error of a write ("a name like this already exists") stays on screen, and where. It belongs to the folder and the action
 * that raised it: it goes when the person changes folder, when something succeeds, or by itself after [AUTO_CLEAR_MS]. A notice that
 * needs the person to answer (an answer lost on the way, a write that retries by itself) stays until they do.
 */
internal object NoticeRules {
    const val AUTO_CLEAR_MS = 8_000L

    fun autoClears(n: WriteNotice): Boolean = n is WriteNotice.Failed || n is WriteNotice.PhotosSkipped

    /** Whether a notice raised in [raisedIn] may still be shown in [folder]. */
    fun belongsTo(raisedIn: String, folder: String): Boolean = raisedIn == folder

    fun folderKey(space: String, path: String): String = "$space\u0000$path"
}
