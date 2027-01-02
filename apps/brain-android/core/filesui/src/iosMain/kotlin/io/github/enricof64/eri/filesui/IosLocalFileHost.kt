// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.ListItem
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.files.ContentCheck
import io.github.enricof64.eri.files.FileItem
import io.github.enricof64.eri.files.FilesBackend
import io.github.enricof64.eri.files.IosNameNormalizer
import io.github.enricof64.eri.files.LocalFile
import io.github.enricof64.eri.files.KeepExpiry
import io.github.enricof64.eri.files.LocalFileIndex
import io.github.enricof64.eri.files.PreviewKind
import io.github.enricof64.eri.files.UploadSource
import io.github.enricof64.eri.files.ZipListing
import io.github.enricof64.eri.filesui.resources.Res
import io.github.enricof64.eri.filesui.resources.archive_entries
import io.github.enricof64.eri.filesui.resources.preview_cannot
import io.github.enricof64.eri.files.FilesError
import kotlinx.cinterop.BetaInteropApi
import kotlinx.cinterop.ExperimentalForeignApi
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import org.jetbrains.compose.resources.stringResource
import platform.Foundation.NSURL
import platform.Foundation.NSUUID
import platform.PhotosUI.PHPickerConfiguration
import platform.PhotosUI.PHPickerConfigurationAssetRepresentationModeCurrent
import platform.PhotosUI.PHPickerResult
import platform.PhotosUI.PHPickerViewController
import platform.PhotosUI.PHPickerViewControllerDelegateProtocol
import platform.darwin.dispatch_get_main_queue
import platform.darwin.dispatch_group_create
import platform.darwin.dispatch_group_enter
import platform.darwin.dispatch_group_leave
import platform.darwin.dispatch_group_notify
import platform.UIKit.UIDocumentPickerDelegateProtocol
import platform.UIKit.UIDocumentPickerViewController
import platform.UniformTypeIdentifiers.UTTypeItem
import platform.darwin.NSObject

/**
 * Local copies on iOS: downloads into `Application Support/ERIFiles/local/<revision>/<real name>` in chunks (a partial file is
 * continued with a range request), keeps the [LocalFileIndex] (one copy per item and revision; pinned ones survive the LRU) and
 * draws what the app can itself: PDF (PDFKit, [IosPdfEngine]), pictures (UIKit decodes HEIC), audio and video (AVKit, [IosMediaPlayer])
 * and the listing of a ZIP archive. Everything else gets the details card, whose "Open with" is Quick Look and whose Share is the share sheet. The real name is kept as the file name so Quick Look
 * shows it and finds the type from the extension.
 */
@OptIn(ExperimentalForeignApi::class, BetaInteropApi::class)
class IosLocalFileHost(
    private val index: LocalFileIndex,
    private val nowMs: () -> Long,
    private val pdf: PdfEngine = IosPdfEngine,
) : LocalFileHost {
    private val dir get() = IosFiles.appDir("local")
    private val outgoing get() = IosFiles.appDir("outgoing")

    /** One download per revision at a time: the list's thumbnail and the viewer can ask for the same file together. */
    private val gate = Mutex()
    private val locks = HashMap<String, Mutex>()
    private suspend fun lockFor(base: String): Mutex = gate.withLock { locks.getOrPut(base) { Mutex() } }

    override suspend fun fetch(backend: FilesBackend, space: String, item: FileItem, onProgress: (Float) -> Unit): String =
        withContext(Dispatchers.Default) {
            val base = safeBase(space, item)
            // Two callers on the same revision used to share one `.part` file: one moved it away while the other still
            // appended to it ("cannot finish the local copy", an uncaught crash). The second waits, then finds the finished copy.
            lockFor(base).withLock {
                index.find(space, item.id, item.etag, nowMs())?.let { f ->
                    "$dir/${f.file}".takeIf { IosFiles.exists(it) && IosFiles.size(it) == f.size }?.let { return@withLock it }
                }
                val folder = "$dir/$base"
                IosFiles.mkdirs(folder)
                val part = "$folder/.part"
                val out = "$folder/${IosNameNormalizer.nfc(item.name)}"
                try {
                    var offset = if (IosFiles.exists(part)) IosFiles.size(part).coerceAtMost(item.size) else 0L
                    if (offset == 0L) IosFiles.delete(part)
                    val chunk = 1L shl 20
                    // every piece must be of THIS revision, and the whole must match the server's hash
                    val check = ContentCheck(item.hash)
                    if (offset > 0) check.feedExisting(offset) { o, max -> IosFiles.read(part, o, max) }
                    while (offset < item.size) {
                        val b = backend.readContentOf(space, item.id, item.etag, offset, minOf(chunk, item.size - offset))
                        if (b.isEmpty()) break
                        check.feed(b)
                        // a failed write throws: a truncated file is never counted as progress
                        try { IosFiles.append(part, b) } catch (e: Exception) { IosFiles.delete(part); throw e }
                        offset += b.size
                        onProgress(if (item.size > 0) offset.toFloat() / item.size else 1f)
                    }
                    if (offset != item.size) throw FilesError.LocalCopy("the server stopped before the end of the file")
                    // what is on disk, not what the loop counted, decides
                    if (IosFiles.size(part) != item.size) throw FilesError.LocalCopy("the file on disk is shorter than it should be")
                    check.verify()
                    // a failed move is not fatal when the finished copy is already there; otherwise it is an error the caller handles
                    if (!IosFiles.move(part, out)) {
                        if (IosFiles.exists(out) && IosFiles.size(out) == item.size) IosFiles.delete(part)
                        else throw FilesError.LocalCopy("cannot finish the local copy")
                    }
                    index.record(LocalFile(space, item.id, item.etag, "$base/${IosNameNormalizer.nfc(item.name)}", IosFiles.size(out), nowMs()))
                        .filter { it.substringBefore('/') != base }.forEach(::dropCopy)
                    if (!IosFiles.exists(out) || IosFiles.size(out) != item.size) throw FilesError.LocalCopy("the local copy is gone")
                } catch (e: CancellationException) {
                    IosFiles.delete(part)
                    throw e
                } catch (e: Exception) {
                    // a partial file of a failed write is removed, so the next try starts clean and no truncated copy is ever indexed
                    if (e !is FilesError) { IosFiles.delete(part); IosFiles.delete(out) }
                    else if (e is FilesError.Stale || e is FilesError.HashMismatch) IosFiles.delete(part)
                    throw e.toFilesError()
                }
                out
            }
        }

    /** The copy on the phone, found without the network: the exact revision first ([CachedCopy.fresh]), any other one second. Both count as a use. */
    override fun cachedCopy(space: String, item: FileItem): CachedCopy? = runCatching {
        val now = nowMs()
        fun path(f: LocalFile) = "$dir/${f.file}".takeIf { IosFiles.exists(it) && IosFiles.size(it) == f.size }
        index.find(space, item.id, item.etag, now)?.let(::path)?.let { return@runCatching CachedCopy(it, true) }
        index.findAny(space, item.id, now)?.let(::path)?.let { CachedCopy(it, false) }
    }.getOrNull()

    /** One staged PDF per item (`preview/<space>_<item>/<revision>.pdf`): this revision's is fresh, the one that is there otherwise is older. */
    override fun cachedPreviewPdf(space: String, item: FileItem): CachedCopy? = runCatching {
        val folder = "$previews/${safeBase(space, item.id)}"
        val exact = "$folder/${clean(item.etag)}.pdf"
        if (IosFiles.exists(exact) && IosFiles.size(exact) > 0) return@runCatching CachedCopy(exact, true)
        IosFiles.list(folder).firstOrNull { it.endsWith(".pdf") }?.let { "$folder/$it" }?.takeIf { IosFiles.size(it) > 0 }?.let { CachedCopy(it, false) }
    }.getOrNull()

    /** "Keep opened files for": copies unused past the chosen days (pinned ones never) and over the quota go; see [LocalFileIndex.sweep]. */
    override suspend fun sweepExpired() {
        withContext(Dispatchers.Default) {
            runCatching { index.sweep(nowMs()).forEach(::dropCopy) }
            runCatching { sweepPreviews() }
        }
    }

    /** The office preview PDFs are not in the index: each item's preview folder follows the same days (a month for "always"), pinned items excepted. */
    private fun sweepPreviews() {
        val now = nowMs(); val days = index.keep.days
        val pinned = index.pinnedItems().map { (space, id) -> safeBase(space, id) }.toSet()
        for (name in IosFiles.list(previews)) {
            val path = "$previews/$name"
            if (KeepExpiry.isExpired(IosFiles.modifiedMs(path), now, days, pinned = name in pinned)) IosFiles.delete(path)
        }
    }

    /** The index names `<revision>/<name>`: the whole revision folder goes. */
    private fun dropCopy(file: String) = IosFiles.delete("$dir/${file.substringBefore('/')}")

    override fun forget(space: String, itemId: String) {
        index.forget(space, itemId).forEach(::dropCopy)
        IosFiles.delete("$previews/${safeBase(space, itemId)}")
    }

    private fun safeBase(space: String, item: FileItem): String = safeBase(space, item.id) + "_" + clean(item.etag)

    /** The part shared by every revision of one item: the folder of its office previews is named with it. */
    private fun safeBase(space: String, itemId: String): String = clean("${space}_$itemId")

    private fun clean(s: String) = s.map { if (it.isLetterOrDigit() || it == '-') it else '_' }.joinToString("")

    // ---- Office files: the server's page-for-page PDF (spec 1015) is kept as a local file the PDF viewer draws with PDFKit.

    private val previews get() = IosFiles.appDir("preview")

    override val canStagePreviewPdf: Boolean get() = true

    /** One preview per item: `preview/<space>_<item>/<revision>.pdf`; a newer revision replaces the older one. */
    override fun stagePreviewPdf(space: String, item: FileItem, pdf: ByteArray): String? = runCatching {
        val folder = "$previews/${safeBase(space, item.id)}"
        IosFiles.delete(folder)
        IosFiles.mkdirs(folder)
        val out = "$folder/${clean(item.etag)}.pdf"
        try { IosFiles.append(out, pdf) } catch (e: Exception) { IosFiles.delete(folder); throw e }
        out
    }.getOrNull()

    /** A PDF PDFKit cannot open (damaged, locked, no pages) gets the details card, not a blank viewer. */
    override fun canRender(kind: PreviewKind, handle: String): Boolean = when (kind) {
        PreviewKind.PDF -> this.pdf.canDraw(handle)
        // a `.gz` or a damaged archive has no listing: the details card (and Quick Look) take over
        PreviewKind.ARCHIVE -> zipNames(handle) != null
        else -> true
    }

    /** The names in a ZIP, read from its central directory (no unzip: only the tail of the file is touched). */
    private fun zipNames(path: String): List<String>? = ZipListing.names(IosFiles.size(path)) { off, len -> IosFiles.read(path, off, len) }

    override suspend fun pdfThumbnail(handle: String, widthPx: Int): ImageBitmap? = withContext(Dispatchers.Default) {
        when (val r = pdf.openChecked(handle)) {
            is PdfOpenResult.Failed -> null
            is PdfOpenResult.Opened -> try { r.doc.render(0, widthPx) } finally { r.doc.close() }
        }
    }

    // ---- the editor inside the app (a WKWebView) and text files made in the app

    override val canEditOffice: Boolean get() = true

    @Composable
    override fun OfficeEditorView(
        load: io.github.enricof64.eri.files.EditorLoad, renewed: io.github.enricof64.eri.files.EditSession?, renewCount: Int, saveTick: Int,
        onLoaded: () -> Unit, onFailed: () -> Unit, modifier: Modifier,
    ) = IosOfficeEditor(load, renewed, renewCount, saveTick, onLoaded, onFailed, modifier)

    override val canStageText: Boolean get() = true

    override fun stageText(name: String, text: String): PickedFile? = stageBytes(name, text.encodeToByteArray())

    override fun canShow(kind: PreviewKind) =
        kind == PreviewKind.PDF || kind == PreviewKind.IMAGE || kind == PreviewKind.AUDIO || kind == PreviewKind.VIDEO || kind == PreviewKind.ARCHIVE

    @Composable
    override fun View(kind: PreviewKind, handle: String, name: String, modifier: Modifier) {
        when (kind) {
            PreviewKind.PDF -> PdfPagesView(pdf, handle, modifier)
            PreviewKind.IMAGE -> {
                val bmp by produceState<ImageBitmap?>(null, handle) { value = withContext(Dispatchers.Default) { IosFiles.decodeImage(handle) } }
                bmp?.let { Image(it, name, modifier, contentScale = ContentScale.Fit) } ?: Text(stringResource(Res.string.preview_cannot), modifier.padding(24.dp))
            }
            PreviewKind.AUDIO, PreviewKind.VIDEO -> IosMediaPlayer(handle, modifier)
            PreviewKind.ARCHIVE -> {
                val names by produceState<List<String>?>(null, handle) { value = withContext(Dispatchers.Default) { zipNames(handle) } }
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

    override fun openWith(handle: String, name: String) = IosQuickLook.preview(handle, name)
    override fun share(handle: String, name: String) = IosQuickLook.share(handle)

    // ---- Upload files: the system document picker. Each pick is COPIED (asCopy) and then moved under outgoing/, because a queued
    // upload may run long after the picker's temporary file is gone.

    @Composable
    override fun rememberFilePicker(onPicked: (List<PickedFile>) -> Unit): (() -> Unit)? {
        val callback = remember { Holder(onPicked) }.also { it.onPicked = onPicked }
        return { present(callback) }
    }

    private class Holder(var onPicked: (List<PickedFile>) -> Unit)

    /** The picker keeps its delegate weakly; the one on screen is held here. */
    private var delegate: PickerDelegate? = null

    private fun present(h: Holder) {
        val top = IosFiles.topViewController() ?: return
        val picker = UIDocumentPickerViewController(forOpeningContentTypes = listOf(UTTypeItem), asCopy = true)
        picker.allowsMultipleSelection = true
        val d = PickerDelegate { urls -> h.onPicked(urls.mapNotNull(::adopt)) }.also { delegate = it }
        picker.delegate = d
        top.presentViewController(picker, animated = true, completion = null)
    }

    // ---- Upload photos: the system photo picker (PHPicker). It runs out of process and hands back only what the person picked, so the
    // app needs no permission for the library. The file it lends is deleted when the callback returns, so it is adopted INSIDE the callback.

    @Composable
    override fun rememberPhotoPicker(onPicked: (List<PickedFile>, Int) -> Unit): (() -> Unit)? {
        val callback = remember { PhotoHolder(onPicked) }.also { it.onPicked = onPicked }
        return { presentPhotos(callback) }
    }

    private class PhotoHolder(var onPicked: (List<PickedFile>, Int) -> Unit)

    private var photoDelegate: PhotoPickerDelegate? = null

    private fun presentPhotos(h: PhotoHolder) {
        val top = IosFiles.topViewController() ?: return
        val config = PHPickerConfiguration()
        config.selectionLimit = 0L // no limit; the default filter is photos and videos
        // "current" = the file as it is in the library. The default (automatic) converts HEIC to JPEG and HEVC to H.264 on the way out.
        config.preferredAssetRepresentationMode = PHPickerConfigurationAssetRepresentationModeCurrent
        val picker = PHPickerViewController(configuration = config)
        val d = PhotoPickerDelegate { results -> receivePhotos(results, h) }.also { photoDelegate = it }
        picker.delegate = d
        top.presentViewController(picker, animated = true, completion = null)
    }

    private fun receivePhotos(results: List<PHPickerResult>, h: PhotoHolder) {
        if (results.isEmpty()) return
        // each callback owns one slot, so the threads it runs on never write the same cell
        val out = arrayOfNulls<PickedFile>(results.size)
        val group = dispatch_group_create()
        results.forEachIndexed { i, r ->
            val provider = r.itemProvider
            // the concrete type the asset is stored as (public.heic, public.jpeg, com.apple.quicktime-movie, ...), not a generic parent
            val type = provider.registeredTypeIdentifiers.filterIsInstance<String>().firstOrNull { !it.startsWith("com.apple.live-photo") && !it.startsWith("dyn.") }
                ?: if (provider.hasItemConformingToTypeIdentifier("public.movie")) "public.movie" else "public.image"
            val base = provider.suggestedName
            dispatch_group_enter(group)
            provider.loadFileRepresentationForTypeIdentifier(type) { url, error ->
                try {
                    if (url != null && error == null) out[i] = adopt(url, photoName(base, url))
                } finally {
                    dispatch_group_leave(group)
                }
            }
        }
        dispatch_group_notify(group, dispatch_get_main_queue()) {
            val ok = out.filterNotNull()
            h.onPicked(ok, results.size - ok.size)
        }
    }

    /** `<suggested name>.<extension of the delivered file>`; the system writes `jpeg` where the camera roll says `jpg`. */
    private fun photoName(suggested: String?, url: NSURL): String? {
        val base = suggested?.trim()?.replace("/", "_").orEmpty().ifEmpty { return null }
        val ext = (url.pathExtension ?: "").let { if (it.equals("jpeg", ignoreCase = true)) "jpg" else it }
        return if (ext.isEmpty()) base else "$base.$ext"
    }

    /** Moves a picked copy to `outgoing/<id>/<NFC name>`: iOS volumes may hand back decomposed (NFD) names, the server compares NFC. */
    private fun adopt(url: NSURL, nameOverride: String? = null): PickedFile? {
        val src = url.path ?: return null
        val name = IosNameNormalizer.nfc(nameOverride ?: url.lastPathComponent ?: return null)
        val folder = "$outgoing/${NSUUID().UUIDString}"
        IosFiles.mkdirs(folder)
        val to = "$folder/$name"
        if (!IosFiles.move(src, to) && !IosFiles.copy(src, to)) return null
        return PickedFile(name, IosFiles.size(to), to)
    }

    // ---- scanner and printer support: a finished PDF is staged like a picked file; printing hands the file to AirPrint's own dialog.

    override val canStageBytes: Boolean get() = true

    override fun stageBytes(name: String, bytes: ByteArray): PickedFile? {
        val clean = IosNameNormalizer.nfc(name.substringAfterLast('/').trim().ifEmpty { "file" })
        val folder = "$outgoing/${NSUUID().UUIDString}"
        IosFiles.mkdirs(folder)
        val to = "$folder/$clean"
        // a write that fails leaves nothing behind: no truncated file is queued for upload
        return runCatching { IosFiles.append(to, bytes); PickedFile(clean, IosFiles.size(to), to) }.onFailure { IosFiles.delete(folder) }.getOrNull()
    }

    // "Scan a document": the system document camera, one PDF (spec 1017); null where there is no camera (simulator)
    @Composable
    override fun rememberDocumentScanner(onScanned: (PickedFile) -> Unit): (() -> Unit)? =
        io.github.enricof64.eri.filesui.scan.rememberIosDocumentScanner(::stageBytes, onScanned)

    override val canPrint: Boolean get() = true

    @Composable
    override fun rememberSystemPrint(): ((handle: String, name: String, kind: PreviewKind) -> Boolean)? = { handle, name, kind ->
        if (kind != PreviewKind.PDF && kind != PreviewKind.IMAGE || !IosFiles.exists(handle)) false
        else {
            val c = platform.UIKit.UIPrintInteractionController.sharedPrintController
            val info = platform.UIKit.UIPrintInfo.printInfo()
            info.jobName = name.take(80)
            c.printInfo = info
            c.printingItem = NSURL.fileURLWithPath(handle)
            c.presentAnimated(true, completionHandler = null)
            true
        }
    }

    /** Only what this host itself holds (downloads and staged files): a forged handle must not read another file of the app. */
    override fun readLocal(handle: String, maxBytes: Int): ByteArray? {
        val ok = handle.startsWith(dir + "/") || handle.startsWith(outgoing + "/")
        if (!ok || ".." in handle || !IosFiles.exists(handle) || IosFiles.size(handle) > maxBytes) return null
        return IosFiles.readAll(handle)
    }

    override fun uploadSource(): UploadSource = object : UploadSource {
        override suspend fun read(source: String, offset: Long, max: Int): ByteArray =
            withContext(Dispatchers.Default) { IosFiles.read(source, offset, max) }
    }
}

private class PhotoPickerDelegate(private val done: (List<PHPickerResult>) -> Unit) : NSObject(), PHPickerViewControllerDelegateProtocol {
    override fun picker(picker: PHPickerViewController, didFinishPicking: List<*>) {
        picker.dismissViewControllerAnimated(true, completion = null)
        done(didFinishPicking.filterIsInstance<PHPickerResult>())
    }
}

private class PickerDelegate(private val done: (List<NSURL>) -> Unit) : NSObject(), UIDocumentPickerDelegateProtocol {
    override fun documentPicker(controller: UIDocumentPickerViewController, didPickDocumentsAtURLs: List<*>) {
        done(didPickDocumentsAtURLs.filterIsInstance<NSURL>())
    }
    override fun documentPickerWasCancelled(controller: UIDocumentPickerViewController) = Unit
}
