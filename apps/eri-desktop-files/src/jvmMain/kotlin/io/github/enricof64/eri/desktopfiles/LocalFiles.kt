// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.produceState
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.toComposeImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.files.EditSession
import io.github.enricof64.eri.files.EditorLoad
import io.github.enricof64.eri.files.FileItem
import io.github.enricof64.eri.files.FilesBackend
import io.github.enricof64.eri.files.FilesError
import io.github.enricof64.eri.files.PreviewKind
import io.github.enricof64.eri.files.UploadSource
import io.github.enricof64.eri.filesui.LocalFileHost
import io.github.enricof64.eri.filesui.PdfEngine
import io.github.enricof64.eri.filesui.PdfPagesView
import io.github.enricof64.eri.filesui.canDraw
import io.github.enricof64.eri.filesui.PickedFile
import io.github.enricof64.eri.filesui.resources.Res
import io.github.enricof64.eri.filesui.resources.office_browser_page_direct
import io.github.enricof64.eri.filesui.resources.office_browser_page_note
import io.github.enricof64.eri.filesui.resources.office_browser_title
import io.github.enricof64.eri.filesui.resources.preview_cannot
import java.awt.FileDialog
import java.awt.Frame
import java.io.File
import java.io.RandomAccessFile
import java.text.Normalizer
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import org.jetbrains.compose.resources.stringResource

/**
 * Local copies on the Mac, for what the server does not render (the original of a PDF, a HEIC picture, a video, an archive, anything):
 * downloaded in chunks into `<cache>/<space>_<id>_<revision>/<real name>` (a partial file is continued with a range request, a copy
 * of the same revision is reused), and drawn when the shell can itself (pictures: JPEG, PNG, GIF, WebP, BMP). Everything else gets the
 * details card, whose "Open with" is `open` (the Mac's own default application) and whose Share is "show in Finder". Also the "Upload
 * files" picker (the system file dialog) and the bytes of a picked file for the upload queue.
 * [open] is injected so a test does not start applications.
 */
class MacLocalFileHost(
    private val cacheDir: File,
    private val open: (List<String>) -> Unit = ::runOpen,
    private val maxAgeDays: Long = 30,
    private val pdf: PdfEngine = MacPdfEngine,
    /** Opens an address in the default browser; false when nothing could. Injected so a test starts no browser. */
    private val browse: (String) -> Boolean = ::runBrowse,
) : LocalFileHost {

    /** One download per destination at a time: two callers used to share one `.part` file and trample each other. */
    private val gate = LocalCopyGate()

    override suspend fun fetch(backend: FilesBackend, space: String, item: FileItem, onProgress: (Float) -> Unit): String =
        withContext(Dispatchers.IO) {
            val folder = File(cacheDir, safeBase(space, item)).apply { mkdirs() }
            val out = File(folder, leaf(item.name))
            gate.lockFor(out.path).withLock {
                if (out.isFile && out.length() == item.size) { out.setLastModified(System.currentTimeMillis()); return@withLock out.path }
                val part = File(folder, ".part")
                try {
                    var offset = if (part.isFile) part.length().coerceAtMost(item.size) else 0L
                    if (offset == 0L) part.delete()
                    val chunk = 1L shl 20
                    if (item.size == 0L) part.writeBytes(ByteArray(0))
                    while (offset < item.size) {
                        val b = backend.readContent(space, item.id, offset, minOf(chunk, item.size - offset))
                        if (b.isEmpty()) break
                        part.appendBytes(b); offset += b.size
                        onProgress(offset.toFloat() / item.size)
                    }
                    if (offset != item.size) throw FilesError.Other("local_copy", 0, "the server stopped before the end of the file")
                    finishLocalCopy(part, out, item.size)
                } catch (e: CancellationException) {
                    part.delete()
                    throw e
                }
                out.path
            }
        }

    override fun forget(space: String, itemId: String) {
        cacheDir.listFiles { f -> f.name.startsWith("${safe(space)}_${safe(itemId)}_") }?.forEach { it.deleteRecursively() }
    }

    /** Removes copies not used for [maxAgeDays] days. Call once when the app opens. */
    fun prune(nowMs: Long = System.currentTimeMillis()) {
        val limit = nowMs - TimeUnit.DAYS.toMillis(maxAgeDays)
        cacheDir.listFiles { f -> f.isDirectory }?.filter { d -> (d.listFiles()?.maxOfOrNull { it.lastModified() } ?: d.lastModified()) < limit }?.forEach { it.deleteRecursively() }
        // the preview PDFs of office files are plain files next to the folders
        cacheDir.listFiles { f -> f.isFile && f.name.contains(".preview.pdf") && f.lastModified() < limit }?.forEach { it.delete() }
    }

    override fun canShow(kind: PreviewKind) = kind == PreviewKind.IMAGE || kind == PreviewKind.PDF

    override val canStagePreviewPdf: Boolean get() = true

    /** One preview PDF per item and revision next to the downloads (`<space>_<id>_<n>.preview.pdf`); a newer revision's copy replaces the old. */
    override fun stagePreviewPdf(space: String, item: FileItem, pdf: ByteArray): String? = runCatching {
        val prefix = "${safe(space)}_${safe(item.id)}_"
        val keep = "${safeBase(space, item)}.preview.pdf"
        cacheDir.mkdirs()
        cacheDir.listFiles { f -> f.isFile && f.name.startsWith(prefix) && f.name.endsWith(".preview.pdf") && f.name != keep }?.forEach { it.delete() }
        val out = File(cacheDir, keep)
        val part = File(cacheDir, "$keep.part")
        part.writeBytes(pdf)
        out.delete()
        check(part.renameTo(out)) { "cannot keep the preview" }
        out.absolutePath
    }.getOrNull()

    override fun canRender(kind: PreviewKind, handle: String): Boolean = when (kind) {
        PreviewKind.IMAGE -> File(handle).let { it.isFile && it.length() <= MAX_IMAGE_BYTES } && decode(handle) != null
        PreviewKind.PDF -> File(handle).isFile && pdf.canDraw(handle)
        else -> false
    }

    override suspend fun pdfThumbnail(handle: String, widthPx: Int): ImageBitmap? = MacPdfEngine.firstPage(handle, widthPx)

    // ---- the document editor: the default browser, through a page of this app on the loopback interface (OfficeBrowserSession)

    override val canEditOffice: Boolean get() = true

    @Composable
    override fun OfficeEditorView(
        load: EditorLoad, renewed: EditSession?, renewCount: Int, saveTick: Int,
        onLoaded: () -> Unit, onFailed: () -> Unit, modifier: Modifier,
    ) {
        val texts = BrowserEditorTexts(
            stringResource(Res.string.office_browser_title), stringResource(Res.string.office_browser_page_note), stringResource(Res.string.office_browser_page_direct),
        )
        BrowserEditorPanel(load, texts, renewed, renewCount, saveTick, onLoaded, onFailed, browse, modifier)
    }

    @Composable
    override fun View(kind: PreviewKind, handle: String, name: String, modifier: Modifier) {
        if (kind == PreviewKind.PDF) { PdfPagesView(pdf, handle, modifier); return }
        val bmp by produceState<ImageBitmap?>(null, handle) { value = withContext(Dispatchers.Default) { decode(handle) } }
        bmp?.let { Image(it, name, modifier, contentScale = ContentScale.Fit) } ?: Text(stringResource(Res.string.preview_cannot), modifier.padding(24.dp))
    }

    override fun openWith(handle: String, name: String) = open(listOf(handle))
    override fun share(handle: String, name: String) = open(listOf("-R", handle))

    // ---- Upload files: the system file dialog; the picked files are read where they are, when the queue runs.

    @Composable
    override fun rememberFilePicker(onPicked: (List<PickedFile>) -> Unit): (() -> Unit)? = {
        val d = FileDialog(null as Frame?, "", FileDialog.LOAD).apply { isMultipleMode = true; isVisible = true }
        onPicked(d.files.orEmpty().filter { it.isFile }.map { PickedFile(Normalizer.normalize(it.name, Normalizer.Form.NFC), it.length(), it.absolutePath) })
    }

    override fun uploadSource(): UploadSource = FileUploadSource

    companion object {
        const val MAX_IMAGE_BYTES = 64L * 1024 * 1024

        private fun safe(s: String) = s.map { if (it.isLetterOrDigit() || it == '-') it else '_' }.joinToString("")
        private fun safeBase(space: String, item: FileItem) = "${safe(space)}_${safe(item.id)}_${safe(item.etag)}"

        /** The name as one file name: the server's names never hold a slash, but a copy on disk must not be able to leave its folder. */
        fun leaf(name: String): String = name.replace('/', '_').replace(':', '_').trim().ifEmpty { "file" }.let { if (it == "." || it == "..") "file" else it }

        private fun decode(path: String): ImageBitmap? = runCatching { org.jetbrains.skia.Image.makeFromEncoded(File(path).readBytes()).toComposeImageBitmap() }.getOrNull()

        /** The default browser; false when there is none (the screen then says so). */
        internal fun runBrowse(url: String): Boolean = runCatching {
            if (System.getProperty("os.name").orEmpty().startsWith("Mac")) ProcessBuilder("/usr/bin/open", url).start()
            else java.awt.Desktop.getDesktop().browse(java.net.URI(url))
        }.isSuccess

        private fun runOpen(args: List<String>) {
            runCatching {
                if (System.getProperty("os.name").orEmpty().startsWith("Mac")) ProcessBuilder(listOf("/usr/bin/open") + args).start()
                else java.awt.Desktop.getDesktop().open(File(args.last()))
            }
        }
    }
}

/** The bytes of a picked file: its `ref` is the absolute path. Empty before the end means the file is gone (the queue then says so). */
object FileUploadSource : UploadSource {
    override suspend fun read(source: String, offset: Long, max: Int): ByteArray = withContext(Dispatchers.IO) {
        val f = File(source)
        if (!f.isFile) return@withContext ByteArray(0)
        RandomAccessFile(f, "r").use { r ->
            if (offset >= r.length()) return@use ByteArray(0)
            r.seek(offset)
            val buf = ByteArray(minOf(max.toLong(), r.length() - offset).toInt())
            r.readFully(buf)
            buf
        }
    }
}
