// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import io.github.enricof64.eri.files.FileItem
import io.github.enricof64.eri.files.FilesAddressStore
import io.github.enricof64.eri.files.FilesBackend
import io.github.enricof64.eri.files.FilesRepository
import io.github.enricof64.eri.files.PinStore
import io.github.enricof64.eri.files.PreviewKind
import io.github.enricof64.eri.files.UploadManager
import io.github.enricof64.eri.files.UploadSource

/**
 * What the platform gives the viewers: a LOCAL copy of a file (PDF, audio, video and archives need one), the drawing of the
 * kinds only the platform can show, and the secondary actions. A host that cannot draw a kind returns false from [canShow]:
 * the screen then shows the details card (never a jump to another app); "open with" stays a secondary button.
 */
interface LocalFileHost {
    /** Finds or downloads [item] and returns a handle for [View]. [onProgress] is 0..1. Failures are `FilesError`. */
    suspend fun fetch(backend: FilesBackend, space: String, item: FileItem, onProgress: (Float) -> Unit): String

    fun canShow(kind: PreviewKind): Boolean

    /** Whether [stagePreviewPdf] works here: without it the server is not even asked for the office PDF. */
    val canStagePreviewPdf: Boolean get() = false

    /**
     * Keeps [pdf] (the page-for-page preview of the office file [item], spec 1015) as a local file the PDF viewer can draw and returns its
     * handle for [View] with [PreviewKind.PDF]; null when this platform cannot. One copy per item and revision: a newer one replaces the old.
     */
    fun stagePreviewPdf(space: String, item: FileItem, pdf: ByteArray): String? = null

    /**
     * The copy of [item] that is ALREADY on this phone, found without the network (disk and index only); null when there is none. It is
     * marked as used (so "keep opened files for..." counts an open). [CachedCopy.fresh] = the revision is the one the app last knew.
     */
    fun cachedCopy(space: String, item: FileItem): CachedCopy? = null

    /** The office preview PDF kept by [stagePreviewPdf] for [item], found without the network; [CachedCopy.fresh] as above. Null when none. */
    fun cachedPreviewPdf(space: String, item: FileItem): CachedCopy? = null

    /** The bytes of the entry [entry] of the ZIP-based local copy [handle] (a .docx keeps its text in `word/document.xml`), at most [maxBytes]; null when this platform cannot or the entry is missing or larger. */
    fun readZipEntry(handle: String, entry: String, maxBytes: Int): ByteArray? = null

    /** Whether the local copy [handle] can really be drawn (a damaged or password PDF cannot): false = the details card. Cheap; default yes. */
    fun canRender(kind: PreviewKind, handle: String): Boolean = true

    @Composable
    fun View(kind: PreviewKind, handle: String, name: String, modifier: Modifier)

    fun openWith(handle: String, name: String)
    fun share(handle: String, name: String)

    /** The system file picker for "Upload files", or null when this platform has none yet (the action is then not offered). */
    @Composable
    fun rememberFilePicker(onPicked: (List<PickedFile>) -> Unit): (() -> Unit)? = null

    /**
     * "Upload photos": the system photo picker (photos and videos, several at once; it shows only what the person picks, so the app asks
     * for no access to the library). Each pick is handed over as a [PickedFile] the same queue reads, with the ORIGINAL bytes (no conversion) and [skipped] = how many picks could not be read. Null where the platform has none.
     */
    @Composable
    fun rememberPhotoPicker(onPicked: (files: List<PickedFile>, skipped: Int) -> Unit): (() -> Unit)? = null

    /** Reads the bytes of a [PickedFile.ref] for the upload driver; null when the platform cannot upload yet. */
    fun uploadSource(): UploadSource? = null

    /**
     * Removes the local copies that are past their time ("Keep opened files for": days since the last use) and over the quota. Pinned
     * items are never removed. Called when the app opens and about every 24 hours while it stays open, and when the setting changes.
     */
    suspend fun sweepExpired() {}

    /** Drops what was downloaded for an item no longer pinned (the file the index named). */
    fun forget(space: String, itemId: String) {}

    /** The first page of the PDF at [handle] drawn [widthPx] wide, for a list row; null when this platform cannot (the icon stays). */
    suspend fun pdfThumbnail(handle: String, widthPx: Int): androidx.compose.ui.graphics.ImageBitmap? = null

    /**
     * "Scan a document": returns a launcher that captures one or more pages and hands the finished PDF to [onScanned] (a [PickedFile] the
     * upload queue can read), or null when this platform has no scanner (the action is then not offered).
     */
    @Composable
    fun rememberDocumentScanner(onScanned: (PickedFile) -> Unit): (() -> Unit)? = null

    /** Whether this platform can show the document editor inside the app (a WebView on Android). Without it Edit, View and New document are not offered. */
    val canEditOffice: Boolean get() = false

    /**
     * The editor page for [load] (see `OfficeEditing.loadFor`): loads it once, stays on its origin, grants nothing. [renewed] with a higher
     * [renewCount] is a new token to hand to the editor; [saveTick] going up asks it to save. [onLoaded] / [onFailed] report the page.
     */
    @Composable
    fun OfficeEditorView(
        load: io.github.enricof64.eri.files.EditorLoad,
        renewed: io.github.enricof64.eri.files.EditSession?,
        renewCount: Int,
        saveTick: Int,
        onLoaded: () -> Unit,
        onFailed: () -> Unit,
        modifier: Modifier,
    ) {}

    /** Whether [stageText] works here. */
    val canStageText: Boolean get() = false

    /** Stages [text] as a file the upload queue can read (a new text file made in the app); null when the platform cannot. */
    fun stageText(name: String, text: String): PickedFile? = null

    /** Whether [stageBytes] works here (a scan from a network scanner needs it). */
    val canStageBytes: Boolean get() = false

    /** Stages [bytes] (a finished PDF) as a file the upload queue can read; null when the platform cannot. */
    fun stageBytes(name: String, bytes: ByteArray): PickedFile? = null

    /** Whether the system print dialog is available for a local copy ([print]). */
    val canPrint: Boolean get() = false

    /**
     * The system print dialog: a function that opens it for the local copy at `handle` (a PDF or an image) and returns false when the file
     * could not be prepared; null when this platform has none. Composable because Android prints from an Activity.
     */
    @Composable
    fun rememberSystemPrint(): ((handle: String, name: String, kind: PreviewKind) -> Boolean)? = null

    /** The bytes of the local copy at [handle], at most [maxBytes]; null when unknown or larger. Used to send a file straight to a saved printer. */
    fun readLocal(handle: String, maxBytes: Int): ByteArray? = null
}

/** A copy found on the phone without the network. [fresh] = it is of the revision the app last knew; otherwise an older one. */
class CachedCopy(val handle: String, val fresh: Boolean)

/** Any failure of a local-copy step as a [FilesError] the screens know how to show (a full disk, a storage or index error); a [FilesError] stays as it is. */
internal fun Throwable.toFilesError(): io.github.enricof64.eri.files.FilesError =
    this as? io.github.enricof64.eri.files.FilesError ?: io.github.enricof64.eri.files.FilesError.LocalCopy(message ?: this::class.simpleName.orEmpty(), this)

/**
 * Hands a local copy to another app ("Open with", Share). Null when it went out; the [io.github.enricof64.eri.files.FilesError] when
 * the phone has no app for it or refused: the screen shows its text, the app does not close.
 */
internal inline fun handOff(block: () -> Unit): io.github.enricof64.eri.files.FilesError? =
    try { block(); null } catch (e: io.github.enricof64.eri.files.FilesError) { e }

/** A file the person picked to upload: [ref] is opaque to the app (a content URI) and goes to [UploadSource.read]. */
class PickedFile(val name: String, val size: Long, val ref: String)

/** A host that holds no local files: only the kinds the server renders are shown, the rest gets the details card. */
object NoLocalFiles : LocalFileHost {
    override suspend fun fetch(backend: FilesBackend, space: String, item: FileItem, onProgress: (Float) -> Unit): String =
        throw io.github.enricof64.eri.files.FilesError.Unsupported("no local files on this platform yet")
    override fun canShow(kind: PreviewKind) = false
    @Composable override fun View(kind: PreviewKind, handle: String, name: String, modifier: Modifier) = Unit
    override fun openWith(handle: String, name: String) = Unit
    override fun share(handle: String, name: String) = Unit
}

/** One profile of the profile menu: who it is, and whether it is the one in use. */
class FilesProfileEntry(val id: String, val name: String, val detail: String, val initials: String, val active: Boolean)

/**
 * The person's account as the profile menu shows it. Null in [FilesEnv.account] = a host without profiles (the menu then has only
 * Settings and About). [onSignOut] is null in the demo (there is nothing to sign out of: the demo has [FilesEnv.onExitDemo]).
 */
class FilesAccount(
    val name: String,
    val detail: String,
    val initials: String,
    val profiles: List<FilesProfileEntry> = emptyList(),
    val onSwitch: (String) -> Unit = {},
    val onAddProfile: (() -> Unit)? = null,
    val onSignOut: (() -> Unit)? = null,
    val version: String = "",
)

/**
 * "Connect with a device token": [check] asks the Files server at an address with the pasted `erif_` token and saves nothing;
 * [connect] stores a Files-only profile for it and makes it the active one (called only after [check] said Ok).
 */
interface FilesConnect {
    suspend fun check(address: String, token: String): io.github.enricof64.eri.files.FilesTokenSignIn.Result
    suspend fun connect(url: String, token: String)
}

/** Everything the screens need; built once per profile by the app. [demo] marks invented data (a banner says so). */
class FilesEnv(
    val backend: FilesBackend,
    val repo: FilesRepository,
    val pins: PinStore,
    val local: LocalFileHost,
    val nowMs: () -> Long,
    val demo: Boolean = false,
    /** The upload queue; null when uploads are not offered (the demo, a platform without a picker). */
    val uploads: UploadManager? = null,
    /**
     * Asks the platform to run the upload queue in the background (WorkManager on Android). Null = the platform has no worker: the
     * Files screen then drives the queue itself while it is shown. The queue is the same [uploads] either way.
     */
    val kickUploads: (() -> Unit)? = null,
    /** Where the profile keeps its files server address, for the "Files server" screen; null in the demo (nothing to set). */
    val address: FilesAddressStore? = null,
    /** Unicode rules of the platform (iOS: NFC and case-insensitive collisions); the default sees "e + accent" and "é" as two names, the server decides. */
    val names: io.github.enricof64.eri.files.NameNormalizer = io.github.enricof64.eri.files.NoNormalizer,
    /**
     * The public address of the share gateway (`https://share.example`): the server returns only the path of a link. Null = not
     * known, then a person types it once; [persistShareBase] stores it with the profile (null = it only lasts while the app is open).
     */
    val shareBase: kotlinx.coroutines.flow.MutableStateFlow<String?> = kotlinx.coroutines.flow.MutableStateFlow(null),
    val persistShareBase: (suspend (String) -> Unit)? = null,
    /** Who is signed in, for the profile menu at the top right; null = the host has no profiles. */
    val account: FilesAccount? = null,
    /** Leaves the demo (a banner button and the menu offer it); set by the host whenever [demo] is true. */
    val onExitDemo: (() -> Unit)? = null,
    /** Connect with an address and a device token, from the "Files server" screen; null = the host cannot (the token field is then hidden). */
    val connect: FilesConnect? = null,
    /** Network scanners and printers (saved devices, discovery, HTTP); null = this host offers none (the demo, a platform without them yet). */
    val devices: DevicesEnv? = null,
    /**
     * This device's badge for the shared Downloads (`iPhone`, `Android`): when set, the "+" offers "Save to Downloads", which sends the picked
     * files into `Da sistemare/Downloads/<label>` of the chosen space (docs/dev/eri-files-downloads.md). Null = the host does not offer it.
     */
    val downloadsLabel: String? = null,
    /** The app language (`it`, `en`): the To sort folder is named in it when the server makes the folder on the first add. Null = the server decides. */
    val locale: String? = null,
    /** "Keep opened files for" of this profile; null = the host keeps no local copies on a timer (the demo), the setting is then hidden. */
    val keep: io.github.enricof64.eri.files.KeepDays? = null,
)
