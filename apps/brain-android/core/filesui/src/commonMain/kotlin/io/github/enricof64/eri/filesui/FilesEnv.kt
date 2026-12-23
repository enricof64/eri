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

    /** Whether the local copy [handle] can really be drawn (a damaged or password PDF cannot): false = the details card. Cheap; default yes. */
    fun canRender(kind: PreviewKind, handle: String): Boolean = true

    @Composable
    fun View(kind: PreviewKind, handle: String, name: String, modifier: Modifier)

    fun openWith(handle: String, name: String)
    fun share(handle: String, name: String)

    /** The system file picker for "Upload files", or null when this platform has none yet (the action is then not offered). */
    @Composable
    fun rememberFilePicker(onPicked: (List<PickedFile>) -> Unit): (() -> Unit)? = null

    /** Reads the bytes of a [PickedFile.ref] for the upload driver; null when the platform cannot upload yet. */
    fun uploadSource(): UploadSource? = null

    /** Drops what was downloaded for an item no longer pinned (the file the index named). */
    fun forget(space: String, itemId: String) {}
}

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
)
