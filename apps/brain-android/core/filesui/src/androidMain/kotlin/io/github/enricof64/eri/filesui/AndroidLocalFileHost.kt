// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.Color
import android.graphics.pdf.PdfRenderer
import android.net.Uri
import android.provider.OpenableColumns
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import io.github.enricof64.eri.files.UploadSource
import java.io.FileInputStream
import android.os.ParcelFileDescriptor
import java.util.concurrent.atomic.AtomicBoolean
import android.webkit.MimeTypeMap
import android.widget.MediaController
import android.widget.VideoView
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material3.Icon
import androidx.compose.ui.Alignment
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.ListItem
import androidx.compose.material3.TextButton
import androidx.compose.foundation.layout.Column
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import kotlinx.coroutines.launch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.produceState
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.content.FileProvider
import io.github.enricof64.eri.files.FileItem
import io.github.enricof64.eri.files.FilesBackend
import io.github.enricof64.eri.files.FilesError
import io.github.enricof64.eri.files.LocalFile
import io.github.enricof64.eri.files.LocalFileIndex
import io.github.enricof64.eri.files.PreviewKind
import io.github.enricof64.eri.filesui.resources.Res
import io.github.enricof64.eri.filesui.resources.archive_entries
import io.github.enricof64.eri.filesui.resources.preview_cannot
import io.github.enricof64.eri.filesui.resources.dialog_ok
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import org.jetbrains.compose.resources.stringResource
import java.io.File
import java.io.FileOutputStream
import java.util.zip.ZipFile

/**
 * The platform renderer of S1: Android's own `PdfRenderer` (no dependency). It allows one open page at a time, so renders queue on
 * a lock. [PdfDocument.close] may come from the screen while a page is being drawn: it then waits for that page (no use after close).
 */
object PlatformPdfEngine : PdfEngine {
    override fun open(path: String): PdfOpenResult {
        val pfd = try { ParcelFileDescriptor.open(File(path), ParcelFileDescriptor.MODE_READ_ONLY) } catch (e: Exception) { return PdfOpenResult.Failed(PdfFailure.DAMAGED) }
        val r = try {
            PdfRenderer(pfd)
        } catch (e: SecurityException) {
            runCatching { pfd.close() }; return PdfOpenResult.Failed(PdfFailure.PASSWORD)
        } catch (e: Exception) {
            runCatching { pfd.close() }; return PdfOpenResult.Failed(PdfFailure.DAMAGED)
        }
        return PdfOpenResult.Opened(object : PdfDocument {
            private val lock = Mutex()
            private val closing = AtomicBoolean(false)
            private val closed = AtomicBoolean(false)
            override val pageCount = r.pageCount

            private fun finish() {
                if (closed.compareAndSet(false, true)) { runCatching { r.close() }; runCatching { pfd.close() } }
            }

            override suspend fun render(index: Int, widthPx: Int): ImageBitmap {
                lock.lock()
                try {
                    check(!closing.get()) { "the document is closed" }
                    return withContext(Dispatchers.Default) {
                        r.openPage(index).use { p ->
                            val h = (widthPx.toFloat() * p.height / p.width).toInt().coerceAtLeast(1)
                            val bmp = Bitmap.createBitmap(widthPx, h, Bitmap.Config.ARGB_8888).also { it.eraseColor(Color.WHITE) }
                            p.render(bmp, null, null, PdfRenderer.Page.RENDER_MODE_FOR_DISPLAY)
                            bmp.asImageBitmap()
                        }
                    }
                } finally {
                    lock.unlock()
                    // close() may have come while the page was drawn (its tryLock failed): the last one out closes, after the lock is free
                    if (closing.get() && lock.tryLock()) { try { finish() } finally { lock.unlock() } }
                }
            }

            override fun close() {
                closing.set(true)
                // a page is being drawn: the render closes the document when it ends; otherwise close it now
                if (lock.tryLock()) { try { finish() } finally { lock.unlock() } }
            }
        })
    }
}

/**
 * Local copies on Android: downloads into `cache/eri-files/` in chunks (a partial file is continued with a range request), keeps the
 * [LocalFileIndex] (one copy per item and revision; pinned ones survive the LRU), and draws PDF, picture originals (HEIC, GIF),
 * audio and video (the platform's own player) and a ZIP listing. "Open with" and Share go through a read-only content URI.
 */
class AndroidLocalFileHost(
    private val context: Context,
    private val index: LocalFileIndex,
    private val nowMs: () -> Long = { System.currentTimeMillis() },
    private val pdf: PdfEngine = PlatformPdfEngine,
) : LocalFileHost {
    /**
     * The folder of the opened copies and the one of the pinned copies: both app storage, which the system does not empty. The cache
     * folder is where older versions kept the opened ones (they are moved out once) and where the preview PDFs still live (cheap to make again).
     */
    private val dir get() = File(context.cacheDir, "eri-files").also { it.mkdirs() }
    private val openedDir get() = File(context.filesDir, "eri-files-opened").also { it.mkdirs() }
    private val pinnedDir get() = File(context.filesDir, "eri-files-pinned").also { it.mkdirs() }
    private val store by lazy { LocalCopyStore(openedDir, pinnedDir, legacyDir = dir) }
    private val migrated = AtomicBoolean(false)

    /** One download per destination at a time: two callers used to share one `.part` file and trample each other. */
    private val gate = LocalCopyGate()

    override suspend fun fetch(backend: FilesBackend, space: String, item: FileItem, onProgress: (Float) -> Unit): String =
        withContext(Dispatchers.IO) {
            val name = safeName(space, item)
            gate.lockFor(name).withLock {
                migrateOnce()
                fetchLocalCopy(store, index, backend, space, item, name, nowMs, onProgress).absolutePath
            }
        }

    /** Once per start: pinned copies from the cache folder to the pinned one, then the other old copies to the persistent folder. */
    private fun migrateOnce() {
        if (migrated.compareAndSet(false, true)) runCatching { store.migrate(index.pinnedFiles().map { it.file }); store.migrateLegacy() }
    }

    override suspend fun sweepExpired() {
        withContext(Dispatchers.IO) {
            gate.lockFor("sweep").withLock {
                migrateOnce()
                runCatching { index.sweep(nowMs()).forEach { store.delete(it) } }
            }
        }
    }

    override val canEditOffice: Boolean get() = true

    @Composable
    override fun OfficeEditorView(
        load: io.github.enricof64.eri.files.EditorLoad, renewed: io.github.enricof64.eri.files.EditSession?, renewCount: Int, saveTick: Int,
        onLoaded: () -> Unit, onFailed: () -> Unit, modifier: Modifier,
    ) = AndroidOfficeEditor(load, renewed, renewCount, saveTick, onLoaded, onFailed, modifier)

    @Composable
    override fun rememberFilePicker(onPicked: (List<PickedFile>) -> Unit): (() -> Unit)? {
        val launcher = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { uris ->
            onPicked(uris.mapNotNull { describe(it) })
        }
        return { launcher.launch(arrayOf("*/*")) }
    }

    private fun describe(uri: Uri): PickedFile? = runCatching {
        // keep the read permission: a queued upload may run after the picker's grant would have ended
        runCatching { context.contentResolver.takePersistableUriPermission(uri, Intent.FLAG_GRANT_READ_URI_PERMISSION) }
        context.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE), null, null, null)?.use { c ->
            if (!c.moveToFirst()) return@use null
            val name = c.getString(0)?.takeIf { it.isNotBlank() } ?: return@use null
            val size = if (c.isNull(1)) return@use null else c.getLong(1)
            PickedFile(name, size, uri.toString())
        }
    }.getOrNull()

    override fun uploadSource(): UploadSource = object : UploadSource {
        override suspend fun read(source: String, offset: Long, max: Int): ByteArray = withContext(Dispatchers.IO) {
            // a file sent from another app was copied to private storage (its own grant ends with the receiving screen): read that copy
            if (source.startsWith(AndroidIncomingFiles.FILE_PREFIX)) return@withContext AndroidIncomingFiles(context).read(source, offset, max)
            val uri = Uri.parse(source)
            // a deleted file, a cloud file that is offline, a grant lost in a fresh process: empty = "the file is gone", which the driver
            // turns into a stopped job for the person, never an exception that would stall the queue
            val pfd = try { context.contentResolver.openFileDescriptor(uri, "r") } catch (e: java.io.FileNotFoundException) { null } catch (e: SecurityException) { null }
                ?: return@withContext ByteArray(0)
            pfd.use {
                FileInputStream(it.fileDescriptor).use { s ->
                    s.channel.position(offset)
                    val buf = ByteArray(max)
                    var n = 0
                    while (n < max) { val r = s.read(buf, n, max - n); if (r <= 0) break; n += r }
                    if (n == max) buf else buf.copyOf(n)
                }
            }
        }
    }

    override suspend fun pdfThumbnail(handle: String, widthPx: Int): ImageBitmap? = withContext(Dispatchers.Default) {
        when (val r = pdf.openChecked(handle)) {
            is PdfOpenResult.Failed -> null
            is PdfOpenResult.Opened -> try { r.doc.render(0, widthPx) } finally { r.doc.close() }
        }
    }

    override val canStageText: Boolean get() = true

    override fun stageText(name: String, text: String): PickedFile? = runCatching {
        val f = AndroidIncomingFiles(context).stage(name) { it.writeText(text) }
        PickedFile(f.name, f.size, f.ref)
    }.getOrNull()

    override val canStageBytes: Boolean get() = true

    override fun stageBytes(name: String, bytes: ByteArray): PickedFile? = runCatching {
        val f = AndroidIncomingFiles(context).stage(name) { it.writeBytes(bytes) }
        PickedFile(f.name, f.size, f.ref)
    }.getOrNull()

    override val canPrint: Boolean get() = true

    @Composable
    override fun rememberSystemPrint(): ((handle: String, name: String, kind: PreviewKind) -> Boolean)? = AndroidPrint.rememberPrinter(dir)

    /** Only the files this host itself downloaded (its cache folder): a forged handle must not read another file of the app. */
    override fun readLocal(handle: String, maxBytes: Int): ByteArray? = runCatching {
        val f = File(handle)
        if (!store.owns(f) || !f.isFile || f.length() > maxBytes) null else f.readBytes()
    }.getOrNull()

    @Composable
    override fun rememberDocumentScanner(onScanned: (PickedFile) -> Unit): (() -> Unit)? =
        // the scanner (live camera, edge detection, per-page editing, one PDF): see scan/ScanFlow.kt and docs/dev/eri-files-scanner.md
        io.github.enricof64.eri.filesui.scan.rememberDocumentScanFlow(onScanned = onScanned)

    override val canStagePreviewPdf: Boolean get() = true

    override fun stagePreviewPdf(space: String, item: FileItem, pdf: ByteArray): String? = runCatching {
        val base = safeName(space, item).substringBeforeLast('.', safeName(space, item))
        val prefix = "${space}_${item.id}_".map { if (it.isLetterOrDigit() || it == '-') it else '_' }.joinToString("")
        // one copy per item: the previews of older revisions go
        dir.listFiles()?.filter { it.name.startsWith(prefix) && it.name.endsWith(".preview.pdf") && it.name != "$base.preview.pdf" }?.forEach { it.delete() }
        val out = File(dir, "$base.preview.pdf")
        val part = File(dir, "$base.preview.pdf.part")
        part.writeBytes(pdf)
        out.delete()
        check(part.renameTo(out)) { "cannot keep the preview" }
        out.absolutePath
    }.getOrNull()

    /** The copy on the phone, found without the network: the exact revision first ([CachedCopy.fresh]), any other one second. Both count as a use. */
    override fun cachedCopy(space: String, item: FileItem): CachedCopy? = runCatching {
        val now = nowMs()
        fun file(f: LocalFile) = store.resolve(f.file)?.takeIf { it.length() == f.size }
        index.find(space, item.id, item.etag, now)?.let(::file)?.let { return@runCatching CachedCopy(it.absolutePath, true) }
        index.findAny(space, item.id, now)?.let(::file)?.let { CachedCopy(it.absolutePath, false) }
    }.getOrNull()

    override fun cachedPreviewPdf(space: String, item: FileItem): CachedCopy? = runCatching {
        val base = safeName(space, item).substringBeforeLast('.', safeName(space, item))
        File(dir, "$base.preview.pdf").takeIf { it.isFile && it.length() > 0 }?.let { return@runCatching CachedCopy(it.absolutePath, true) }
        val prefix = "${space}_${item.id}_".map { if (it.isLetterOrDigit() || it == '-') it else '_' }.joinToString("")
        dir.listFiles()?.filter { it.isFile && it.name.startsWith(prefix) && it.name.endsWith(".preview.pdf") && it.length() > 0 }
            ?.maxByOrNull { it.lastModified() }?.let { CachedCopy(it.absolutePath, false) }
    }.getOrNull()

    /** Only the files this host holds; the entry is read with a hard limit (a declared size is not trusted). */
    override fun readZipEntry(handle: String, entry: String, maxBytes: Int): ByteArray? = runCatching {
        val f = File(handle)
        if (!store.owns(f) || !f.isFile) return@runCatching null
        ZipFile(f).use { z ->
            val e = z.getEntry(entry) ?: return@use null
            z.getInputStream(e).use { ins ->
                val out = java.io.ByteArrayOutputStream()
                val buf = ByteArray(16 * 1024)
                while (true) {
                    val n = ins.read(buf)
                    if (n <= 0) break
                    if (out.size() + n > maxBytes) return@use null
                    out.write(buf, 0, n)
                }
                out.toByteArray()
            }
        }
    }.getOrNull()

    override fun forget(space: String, itemId: String) {
        val prefix = "${space}_${itemId}_".map { if (it.isLetterOrDigit() || it == '-') it else '_' }.joinToString("")
        dir.listFiles()?.filter { it.name.startsWith(prefix) && it.name.endsWith(".preview.pdf") }?.forEach { it.delete() }
        index.forget(space, itemId).forEach { store.delete(it) }
    }

    private fun safeName(space: String, item: FileItem): String {
        val ext = item.name.substringAfterLast('.', "").filter { it.isLetterOrDigit() }.take(8)
        val base = "${space}_${item.id}_${item.etag}".map { if (it.isLetterOrDigit() || it == '-') it else '_' }.joinToString("")
        return if (ext.isEmpty()) base else "$base.$ext"
    }

    /** A PDF the engine cannot open (damaged, password, no pages) is answered with the details card, not a blank viewer. */
    override fun canRender(kind: PreviewKind, handle: String): Boolean =
        kind != PreviewKind.PDF || pdf.canDraw(handle)

    override fun canShow(kind: PreviewKind) =
        kind == PreviewKind.PDF || kind == PreviewKind.IMAGE || kind == PreviewKind.AUDIO || kind == PreviewKind.VIDEO || kind == PreviewKind.ARCHIVE

    @Composable
    override fun View(kind: PreviewKind, handle: String, name: String, modifier: Modifier) {
        when (kind) {
            PreviewKind.PDF -> PdfPagesView(pdf, handle, modifier)
            PreviewKind.IMAGE -> {
                val bmp by produceState<Bitmap?>(null, handle) { value = withContext(Dispatchers.IO) { ImageSampling.decode(handle) } }
                bmp?.let { Image(it.asImageBitmap(), name, modifier, contentScale = ContentScale.Fit) }
                    ?: Text(stringResource(Res.string.preview_cannot), modifier.padding(24.dp))
            }
            PreviewKind.AUDIO, PreviewKind.VIDEO -> AndroidView(
                factory = { c ->
                    VideoView(c).also { v ->
                        v.setMediaController(MediaController(c).also { it.setAnchorView(v) })
                        v.setVideoPath(handle)
                        v.setOnPreparedListener { it.start() }
                    }
                },
                modifier = modifier,
            )
            PreviewKind.ARCHIVE -> {
                val names by produceState<List<String>?>(null, handle) { value = withContext(Dispatchers.IO) { zipNames(handle) } }
                val l = names
                if (l == null) Text(stringResource(Res.string.preview_cannot), modifier.padding(24.dp))
                else LazyColumn(modifier.fillMaxSize()) {
                    item { Text(stringResource(Res.string.archive_entries, l.size), Modifier.padding(16.dp)) }
                    items(l) { ListItem(headlineContent = { Text(it) }) }
                }
            }
            else -> Text(stringResource(Res.string.preview_cannot), modifier.padding(24.dp))
        }
    }

    private fun zipNames(path: String): List<String>? =
        runCatching { ZipFile(path).use { z -> z.entries().asSequence().map { it.name }.take(2000).toList() } }.getOrNull()

    override fun openWith(handle: String, name: String) = send(handle, name, Intent.ACTION_VIEW)
    override fun share(handle: String, name: String) = send(handle, name, Intent.ACTION_SEND)

    /** A failure is a [FilesError] ([FilesError.NoApp] when nothing on the phone opens the file): the screen shows its text, the app does not close. */
    private fun send(handle: String, name: String, action: String) {
        val uri: Uri = try { FileProvider.getUriForFile(context, context.packageName + ".erifiles", File(handle)) }
            catch (e: IllegalArgumentException) { throw FilesError.LocalCopy("the file is not where the app keeps its copies", e) }
        val mime = MimeTypeMap.getSingleton().getMimeTypeFromExtension(name.substringAfterLast('.', "").lowercase()) ?: "application/octet-stream"
        val i = Intent(action).apply {
            if (action == Intent.ACTION_SEND) { type = mime; putExtra(Intent.EXTRA_STREAM, uri) } else setDataAndType(uri, mime)
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
            // the chooser passes the read grant on to the app picked only through the clip data
            clipData = android.content.ClipData.newRawUri(name, uri)
        }
        try {
            context.startActivity(if (action == Intent.ACTION_SEND) Intent.createChooser(i, name).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK) else i)
        } catch (e: android.content.ActivityNotFoundException) {
            throw FilesError.NoApp("no app handles $mime", e)
        } catch (e: SecurityException) {
            throw FilesError.NoApp("the app chosen refused the file", e)
        }
    }
}
