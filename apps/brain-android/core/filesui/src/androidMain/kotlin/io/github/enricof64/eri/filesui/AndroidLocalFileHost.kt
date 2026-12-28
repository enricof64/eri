// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.BitmapFactory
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
import androidx.compose.material.icons.filled.Close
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
import io.github.enricof64.eri.files.LocalFile
import io.github.enricof64.eri.files.LocalFileIndex
import io.github.enricof64.eri.files.PreviewKind
import io.github.enricof64.eri.filesui.resources.Res
import io.github.enricof64.eri.filesui.resources.archive_entries
import io.github.enricof64.eri.filesui.resources.preview_cannot
import io.github.enricof64.eri.filesui.resources.action_scan_document
import io.github.enricof64.eri.filesui.resources.dialog_ok
import io.github.enricof64.eri.filesui.resources.scan_add_page
import io.github.enricof64.eri.filesui.resources.scan_cancel
import io.github.enricof64.eri.filesui.resources.scan_failed
import io.github.enricof64.eri.filesui.resources.scan_file_prefix
import io.github.enricof64.eri.filesui.resources.scan_no_camera
import io.github.enricof64.eri.filesui.resources.scan_camera_denied
import io.github.enricof64.eri.filesui.resources.scan_open_settings
import io.github.enricof64.eri.filesui.resources.dialog_cancel
import io.github.enricof64.eri.filesui.resources.scan_remove_page
import io.github.enricof64.eri.filesui.resources.scan_finish
import io.github.enricof64.eri.filesui.resources.scan_page_done
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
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
    private val dir get() = File(context.cacheDir, "eri-files").also { it.mkdirs() }

    override suspend fun fetch(backend: FilesBackend, space: String, item: FileItem, onProgress: (Float) -> Unit): String =
        withContext(Dispatchers.IO) {
            index.find(space, item.id, item.etag, nowMs())?.let { f ->
                File(dir, f.file).takeIf { it.isFile && it.length() == f.size }?.let { return@withContext it.absolutePath }
            }
            val name = safeName(space, item)
            val part = File(dir, "$name.part")
            val out = File(dir, name)
            var offset = if (part.isFile) part.length().coerceAtMost(item.size) else 0L
            if (offset == 0L) part.delete()
            val chunk = 1L shl 20
            FileOutputStream(part, offset > 0).buffered().use { o ->
                while (offset < item.size) {
                    val b = backend.readContent(space, item.id, offset, minOf(chunk, item.size - offset))
                    if (b.isEmpty()) break
                    o.write(b); offset += b.size
                    onProgress(if (item.size > 0) offset.toFloat() / item.size else 1f)
                }
            }
            out.delete()
            check(part.renameTo(out)) { "cannot finish the local copy" }
            index.record(LocalFile(space, item.id, item.etag, name, out.length(), nowMs())).forEach { File(dir, it).delete() }
            out.absolutePath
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

    @Composable
    override fun rememberDocumentScanner(onScanned: (PickedFile) -> Unit): (() -> Unit)? {
        val prefix = stringResource(Res.string.scan_file_prefix)
        val scope = rememberCoroutineScope()
        // the captured pages survive a rotation (and the camera app killing this process): they are plain file paths
        var pages by rememberSaveable { mutableStateOf(listOf<String>()) }
        var pending by rememberSaveable { mutableStateOf<String?>(null) }
        var failed by remember { mutableStateOf(false) }
        var noCamera by remember { mutableStateOf(false) }
        val camera = rememberLauncherForActivityResult(ActivityResultContracts.TakePicture()) { ok ->
            val p = pending; pending = null
            if (ok && p != null && File(p).length() > 0) pages = pages + p else if (pages.isEmpty()) AndroidDocumentScan.clear(context)
        }
        var denied by remember { mutableStateOf(false) }
        fun launchCapture() {
            val f = AndroidDocumentScan.pageFile(context, pages.size + 1)
            pending = f.absolutePath
            // a phone without a camera app (or one that is disabled) has nobody to answer the intent, and a revoked CAMERA grant
            // is a SecurityException: say so instead of crashing
            try {
                camera.launch(FileProvider.getUriForFile(context, context.packageName + ".erifiles", f))
            } catch (e: android.content.ActivityNotFoundException) {
                pending = null; noCamera = true
                if (pages.isEmpty()) AndroidDocumentScan.clear(context)
            } catch (e: SecurityException) {
                pending = null; denied = true
                if (pages.isEmpty()) AndroidDocumentScan.clear(context)
            }
        }
        // the app declares CAMERA (a library merges it): then the system refuses ACTION_IMAGE_CAPTURE until the person has granted it
        val askCamera = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted -> if (granted) launchCapture() else denied = true }
        fun capture() {
            val declared = ScanCameraGate.declaresCamera(context)
            val granted = androidx.core.content.ContextCompat.checkSelfPermission(context, android.Manifest.permission.CAMERA) == android.content.pm.PackageManager.PERMISSION_GRANTED
            when (ScanCameraGate.step(declared, granted)) {
                ScanCameraGate.Step.LAUNCH -> launchCapture()
                ScanCameraGate.Step.ASK -> askCamera.launch(android.Manifest.permission.CAMERA)
            }
        }
        fun discard() { pages = emptyList(); AndroidDocumentScan.clear(context) }
        if (pages.isNotEmpty()) AlertDialog(
            onDismissRequest = {},
            title = { Text(stringResource(Res.string.action_scan_document)) },
            text = {
                Column {
                    Text(stringResource(Res.string.scan_page_done, pages.size))
                    // one small thumbnail per page; tapping one removes it (a blurred page is retaken, not kept)
                    LazyRow(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.padding(vertical = 8.dp)) {
                        itemsIndexed(pages) { i, path ->
                            val thumb by produceState<Bitmap?>(null, path) { value = withContext(Dispatchers.IO) { AndroidDocumentScan.thumbnail(path) } }
                            val label = stringResource(Res.string.scan_remove_page, i + 1)
                            Box(Modifier.size(width = 64.dp, height = 88.dp).clickable(onClickLabel = label) {
                                pages = pages.filterIndexed { j, _ -> j != i }
                                runCatching { File(path).delete() }
                                if (pages.isEmpty()) AndroidDocumentScan.clear(context)
                            }) {
                                thumb?.let { Image(it.asImageBitmap(), label, Modifier.fillMaxSize(), contentScale = ContentScale.Crop) }
                                Icon(Icons.Default.Close, null, Modifier.align(Alignment.TopEnd).size(20.dp).background(androidx.compose.ui.graphics.Color(0xA0000000), CircleShape).padding(2.dp), tint = androidx.compose.ui.graphics.Color.White)
                            }
                        }
                    }
                    TextButton({ discard() }) { Text(stringResource(Res.string.scan_cancel)) }
                }
            },
            confirmButton = {
                TextButton({
                    val shot = pages; pages = emptyList()
                    scope.launch {
                        val staged = withContext(Dispatchers.IO) {
                            val stamp = java.text.SimpleDateFormat("yyyy-MM-dd HH-mm-ss", java.util.Locale.ROOT).format(java.util.Date(nowMs()))
                            runCatching {
                                var ok = false
                                val f = AndroidIncomingFiles(context).stage("$prefix $stamp.pdf") { ok = AndroidDocumentScan.writePdf(shot, it) }
                                if (ok) PickedFile(f.name, f.size, f.ref) else null
                            }.getOrNull().also { AndroidDocumentScan.clear(context) }
                        }
                        if (staged != null) onScanned(staged) else failed = true
                    }
                }) { Text(stringResource(Res.string.scan_finish)) }
            },
            dismissButton = { TextButton({ capture() }) { Text(stringResource(Res.string.scan_add_page)) } },
        )
        if (denied) AlertDialog(
            onDismissRequest = { denied = false },
            text = { Text(stringResource(Res.string.scan_camera_denied)) },
            confirmButton = {
                TextButton({
                    denied = false
                    runCatching { context.startActivity(Intent(android.provider.Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:" + context.packageName)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
                }) { Text(stringResource(Res.string.scan_open_settings)) }
            },
            dismissButton = { TextButton({ denied = false }) { Text(stringResource(Res.string.dialog_cancel)) } },
        )
        if (noCamera) AlertDialog(
            onDismissRequest = { noCamera = false },
            text = { Text(stringResource(Res.string.scan_no_camera)) },
            confirmButton = { TextButton({ noCamera = false }) { Text(stringResource(Res.string.dialog_ok)) } },
        )
        if (failed) AlertDialog(
            onDismissRequest = { failed = false },
            text = { Text(stringResource(Res.string.scan_failed)) },
            confirmButton = { TextButton({ failed = false }) { Text(stringResource(Res.string.dialog_ok)) } },
        )
        return { discard(); capture() }
    }

    override fun forget(space: String, itemId: String) {
        index.forget(space, itemId).forEach { File(dir, it).delete() }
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
                val bmp by produceState<Bitmap?>(null, handle) { value = withContext(Dispatchers.IO) { BitmapFactory.decodeFile(handle) } }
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

    private fun send(handle: String, name: String, action: String) {
        val uri: Uri = FileProvider.getUriForFile(context, context.packageName + ".erifiles", File(handle))
        val mime = MimeTypeMap.getSingleton().getMimeTypeFromExtension(name.substringAfterLast('.', "").lowercase()) ?: "application/octet-stream"
        val i = Intent(action).apply {
            if (action == Intent.ACTION_SEND) { type = mime; putExtra(Intent.EXTRA_STREAM, uri) } else setDataAndType(uri, mime)
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
            // the chooser passes the read grant on to the app picked only through the clip data
            clipData = android.content.ClipData.newRawUri(name, uri)
        }
        context.startActivity(if (action == Intent.ACTION_SEND) Intent.createChooser(i, name).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK) else i)
    }
}
