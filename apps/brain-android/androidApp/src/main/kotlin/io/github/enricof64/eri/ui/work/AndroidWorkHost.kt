// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.work

import android.Manifest
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.BitmapFactory
import android.graphics.ImageDecoder
import android.net.Uri
import android.provider.OpenableColumns
import android.widget.Toast
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.InsertDriveFile
import androidx.compose.material.icons.rounded.PhotoCamera
import androidx.compose.material.icons.rounded.PhotoLibrary
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.produceState
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import androidx.core.net.toUri
import io.github.enricof64.eri.assist.vision.Jpeg
import io.github.enricof64.eri.assist.vision.PhotoFiles
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.work_att_camera
import io.github.enricof64.eri.brainshell.resources.work_att_file
import io.github.enricof64.eri.brainshell.resources.work_att_gallery
import io.github.enricof64.eri.brainshell.resources.work_camera_denied
import io.github.enricof64.eri.brainshell.resources.work_camera_none
import io.github.enricof64.eri.brainshell.work.FilePicker
import io.github.enricof64.eri.brainshell.work.PickedFile
import io.github.enricof64.eri.brainshell.work.TicketDrafts
import io.github.enricof64.eri.brainshell.work.WorkHost
import io.github.enricof64.eri.core.onboarding.generated.resources.maps_close
import io.github.enricof64.eri.shared.BrainServices
import io.github.enricof64.eri.shared.assist.vision.ImageSizing
import io.github.enricof64.eri.shared.assist.vision.ImageSource
import io.github.enricof64.eri.shared.nav.BrainUri
import io.github.enricof64.eri.shared.work.WorkRules
import io.github.enricof64.eri.ui.components.FileDownloads
import io.github.enricof64.eri.ui.maps.CodeMapsPane
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.shared.profile.KeyValueStorage
import io.github.enricof64.eri.wiki.AndroidWikiStorage
import io.github.enricof64.eri.wiki.MinimalWikiHost
import io.github.enricof64.eri.wiki.WikiApi
import io.github.enricof64.eri.wiki.WikiHost
import io.github.enricof64.eri.wiki.WikiIdentity
import io.github.enricof64.eri.wiki.WikiStorage
import io.github.enricof64.eri.wiki.ui.WikiSection
import io.github.enricof64.eri.wiki.wikiEnabled
import io.github.enricof64.eri.wiki.wikiEnabledCached
import io.github.enricof64.eri.wiki.wikiFor
import io.github.enricof64.eri.core.onboarding.generated.resources.Res as CoreRes
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.InputStream

/**
 * What Android's ERI Brain gives the shared Lavoro screens (SPEC 620): the other apps (the browser, ERI Chat), the system pickers
 * and the camera, the files on the phone, the locked web view of the architecture diagram and the maps.
 */
class AndroidWorkHost(private val ctx: Context, private val app: BrainServices) : WorkHost {
    override val projectSharing: io.github.enricof64.eri.chat.ui.ProjectSharing by lazy {
        io.github.enricof64.eri.chat.ui.ProjectSharing(
            kotlinx.coroutines.CoroutineScope(kotlinx.coroutines.SupervisorJob() + kotlinx.coroutines.Dispatchers.Main),
            { app.repository.sharedFolders() }, { app.repository.history().info().sharedFolders })
    }

    override fun openWeb(url: String?, httpsOnly: Boolean) {
        val u = url?.takeIf { it.startsWith("https://") || (!httpsOnly && it.startsWith("http://")) } ?: return
        runCatching { ctx.startActivity(Intent(Intent.ACTION_VIEW, u.toUri()).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
    }

    /**
     * Hand-off to ERI Chat in the work space (SPEC §54.6 links carry the space): a new chat in [projectId] (shared or private)
     * with [draft] in the composer. An ERI Chat without the project parameters still switches to the space and opens.
     */
    override fun newChat(spaceId: String, projectId: String?, visibility: String, draft: String?): Boolean {
        val q = buildList {
            add("space=" + BrainUri.percentEncode(spaceId))
            projectId?.let { add("project=" + BrainUri.percentEncode(it)) }
            add("visibility=" + BrainUri.percentEncode(visibility))
        }.joinToString("&")
        val intent = Intent(Intent.ACTION_VIEW, "brain://chat?$q".toUri()).setPackage(io.github.enricof64.eri.chat.ChatHandoff.chatPackage)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        draft?.takeIf { it.isNotBlank() }?.let { intent.putExtra(Intent.EXTRA_TEXT, it) }
        return runCatching { ctx.startActivity(intent) }.isSuccess
    }

    override fun openCode(spaceId: String, projectId: String, sessionId: String?): Boolean {
        if (sessionId != null && io.github.enricof64.eri.chat.ChatHandoff.openCode(ctx, sessionId, spaceId)) return true
        val uri = "brain://code?space=" + BrainUri.percentEncode(spaceId) + "&project=" + BrainUri.percentEncode(projectId)
        val intent = Intent(Intent.ACTION_VIEW, uri.toUri()).setPackage(io.github.enricof64.eri.chat.ChatHandoff.chatPackage)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        return runCatching { ctx.startActivity(intent) }.isSuccess
    }

    override fun openChat(conversationId: String): Boolean = io.github.enricof64.eri.chat.ChatHandoff.open(ctx, conversationId)

    override fun ticketDrafts(profileId: String): TicketDrafts = TicketDraftStore(ctx, profileId)

    @Composable
    override fun rememberFilePicker(onPicked: (List<PickedFile>) -> Unit, onTooBig: (String) -> Unit): FilePicker = rememberAndroidFilePicker(onPicked, onTooBig)

    override suspend fun openAttachment(name: String, mime: String, bytes: ByteArray): Boolean {
        val uri = withContext(Dispatchers.IO) { TicketFiles.write(ctx, name, bytes) }
        val intent = Intent(Intent.ACTION_VIEW).setDataAndType(uri, mime)
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
        return try {
            ctx.startActivity(intent)
            true
        } catch (_: ActivityNotFoundException) {
            false
        }
    }

    override fun closeAttachments() = TicketFiles.clear(ctx)

    override fun decodeImage(bytes: ByteArray, maxSide: Int): ImageBitmap? {
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeByteArray(bytes, 0, bytes.size, bounds)
        if (bounds.outWidth <= 0 || bounds.outHeight <= 0) return null
        val opts = BitmapFactory.Options().apply { inSampleSize = ImageSizing.sampleSize(bounds.outWidth, bounds.outHeight, maxSide) }
        return BitmapFactory.decodeByteArray(bytes, 0, bytes.size, opts)?.asImageBitmap()
    }

    override val files: (@Composable (vm: io.github.enricof64.eri.brainshell.work.WorkViewModel, projectId: String, rootName: String) -> Unit) = { vm, pid, name -> ProjectFilesTab(vm, pid, name) }

    override val architecture: (@Composable (html: String, key: Any, modifier: Modifier) -> Unit) = { html, key, modifier -> ArchitectureWebView(html, key, modifier) }

    /**
     * «Mappe» of a work project in ERI Brain (SPEC §188.5): the pane shared with ERI Chat (state, Genera/Aggiorna, «solo locale»), the map
     * full screen in the locked WebView of the architecture tab (data/blob only, no network, no storage).
     */
    /**
     * «Wiki» of a work project (SPEC §806 W10, §809): the native wiki narrowed to this project, as a tab of the project page. The
     * tab shows only while the server has the wiki on ([wikiAvailable]); pages read offline once opened.
     */
    override val wiki: (@Composable (spaceId: String, projectId: String) -> Unit) = { _, pid ->
        val profile = app.profiles.state.collectAsState().value.active?.id
        if (profile != null) {
            val host = remember(profile, pid) { projectWikiHost(ctx, app, profile, pid) }
            WikiSection(host, embedded = true)
        }
    }

    @Composable
    override fun wikiAvailable(): Boolean {
        val profile = app.profiles.state.collectAsState().value.active?.id ?: return false
        val host = remember(profile) { projectWikiHost(ctx, app, profile, null) }
        val on by produceState(initialValue = host.wikiEnabledCached(), host) { value = runCatching { host.wikiEnabled() }.getOrDefault(value) }
        return on
    }

    override val maps: (@Composable (spaceId: String, projectId: String) -> Unit) = { spaceId, pid ->
        CodeMapsPane(app.profiles, app.http, spaceId, pid) { page, title, close ->
            Dialog(onDismissRequest = close, properties = DialogProperties(usePlatformDefaultWidth = false)) {
                BackHandler { close() }
                Column(Modifier.fillMaxSize().background(BrainTheme.colors.bg)) {
                    Row(Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                        IconButton(onClick = close) { Icon(Icons.Rounded.Close, stringResource(CoreRes.string.maps_close), tint = BrainTheme.colors.t1) }
                        Text(title, style = BrainType.bodySmall, color = BrainTheme.colors.t1)
                    }
                    ArchitectureWebView(page, key = System.identityHashCode(page), modifier = Modifier.fillMaxSize())
                }
            }
        }
    }
}

/** The wiki host of one project of ERI Work (or, with a null [project], only the flag check): no assistant, back is the tab's. */
private fun projectWikiHost(ctx: Context, app: BrainServices, pid: String, project: String?): WikiHost = MinimalWikiHost(
    identity = object : WikiIdentity {
        override val profileId: String = pid
        override val projectId: String? = project
        override suspend fun api(): WikiApi = app.repository.wikiFor(pid)
    },
    storage = object : WikiStorage { override val cache: KeyValueStorage = AndroidWikiStorage(ctx) },
    onClose = {},
)

// ── picking files on the phone ───────────────────────────────────────────────

/** The system pickers (photos and screenshots, camera, any file) behind one small menu. */
@Composable
private fun rememberAndroidFilePicker(onPicked: (List<PickedFile>) -> Unit, onTooBig: (String) -> Unit): FilePicker {
    val ctx = LocalContext.current
    val c = BrainTheme.colors
    val scope = rememberCoroutineScope()
    var open by remember { mutableStateOf(false) }
    val picked by rememberUpdatedState(onPicked)
    val refused by rememberUpdatedState(onTooBig)
    fun read(uris: List<Uri>, camera: Boolean = false) = scope.launch {
        val out = mutableListOf<PickedFile>()
        uris.forEachIndexed { i, u ->
            val r = readPicked(ctx, u, "foto-${System.currentTimeMillis()}-$i", camera)
            r.file?.let { out += it }
            if (r.tooBig) refused(r.name ?: u.lastPathSegment.orEmpty())
        }
        if (camera) PhotoFiles.clear(ctx)
        picked(out)
    }
    val gallery = rememberLauncherForActivityResult(ActivityResultContracts.PickMultipleVisualMedia(MAX_PICK)) { uris -> read(uris) }
    val documents = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { uris -> read(uris.take(MAX_PICK)) }
    var shot by remember { mutableStateOf<Uri?>(null) }
    val camera = rememberLauncherForActivityResult(ActivityResultContracts.TakePicture()) { ok ->
        val u = shot
        if (ok && u != null) read(listOf(u), camera = true) else PhotoFiles.clear(ctx)
    }
    val denied = stringResource(Res.string.work_camera_denied)
    val noCamera = stringResource(Res.string.work_camera_none)
    fun takePhoto() {
        val u = PhotoFiles.newUri(ctx).also { shot = it }
        try { camera.launch(u) } catch (_: ActivityNotFoundException) { Toast.makeText(ctx, noCamera, Toast.LENGTH_SHORT).show() }
    }
    val askCamera = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        if (ok) takePhoto() else Toast.makeText(ctx, denied, Toast.LENGTH_LONG).show()
    }
    return run {
        FilePicker(show = { open = true }) {
            Box {
                DropdownMenu(expanded = open, onDismissRequest = { open = false }, containerColor = c.s1) {
                    DropdownMenuItem(
                        text = { Text(stringResource(Res.string.work_att_gallery), color = c.t1) },
                        leadingIcon = { Icon(Icons.Rounded.PhotoLibrary, null, tint = c.t2) },
                        onClick = { open = false; gallery.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly)) },
                    )
                    DropdownMenuItem(
                        text = { Text(stringResource(Res.string.work_att_camera), color = c.t1) },
                        leadingIcon = { Icon(Icons.Rounded.PhotoCamera, null, tint = c.t2) },
                        onClick = {
                            open = false
                            if (ContextCompat.checkSelfPermission(ctx, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) takePhoto()
                            else askCamera.launch(Manifest.permission.CAMERA)
                        },
                    )
                    DropdownMenuItem(
                        text = { Text(stringResource(Res.string.work_att_file), color = c.t1) },
                        leadingIcon = { Icon(Icons.Rounded.InsertDriveFile, null, tint = c.t2) },
                        onClick = {
                            open = false
                            try { documents.launch(arrayOf("*/*")) } catch (_: ActivityNotFoundException) { }
                        },
                    )
                }
            }
        }
    }
}

private const val MAX_PICK = 10
/** A camera shot is re-encoded: its long side at most this, and no EXIF (no position) leaves the phone. */
private const val CAMERA_MAX_SIDE = 2560

/** What reading a picked file gave: the file, or why not. */
class PickedRead(val file: PickedFile?, val tooBig: Boolean, val name: String?)

/** Reads a content URI off the main thread; never more than the server would take. */
suspend fun readPicked(ctx: Context, uri: Uri, stem: String, camera: Boolean = false): PickedRead = withContext(Dispatchers.IO) {
    val cr = ctx.contentResolver
    var name: String? = null
    var size = -1L
    runCatching {
        cr.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE), null, null, null)?.use { cur ->
            if (cur.moveToFirst()) {
                val ni = cur.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                if (ni >= 0 && !cur.isNull(ni)) name = cur.getString(ni)
                val si = cur.getColumnIndex(OpenableColumns.SIZE)
                if (si >= 0 && !cur.isNull(si)) size = cur.getLong(si)
            }
        }
    }
    if (camera) {
        val jpeg = runCatching {
            val bmp = ImageDecoder.decodeBitmap(ImageDecoder.createSource(cr, uri)) { decoder, info, _ ->
                decoder.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
                val fit = ImageSizing.fit(info.size.width, info.size.height, CAMERA_MAX_SIDE)
                decoder.setTargetSize(fit.width, fit.height)
            }
            try { Jpeg.encode(bmp, ImageSource.CAMERA, maxLongSide = CAMERA_MAX_SIDE, quality = 85).jpeg } finally { bmp.recycle() }
        }.getOrNull() ?: return@withContext PickedRead(null, false, name)
        if (jpeg.size > WorkRules.MAX_FILE_BYTES) return@withContext PickedRead(null, true, name)
        return@withContext PickedRead(PickedFile(WorkRules.fileName(null, "image/jpeg", stem), "image/jpeg", jpeg), false, name)
    }
    if (size > WorkRules.MAX_FILE_BYTES) return@withContext PickedRead(null, true, name)
    val mime = cr.getType(uri) ?: "application/octet-stream"
    val bytes = runCatching { cr.openInputStream(uri)?.use { readCapped(it, WorkRules.MAX_FILE_BYTES + 1) } }.getOrNull()
        ?: return@withContext PickedRead(null, false, name)
    if (bytes.size > WorkRules.MAX_FILE_BYTES) return@withContext PickedRead(null, true, name)
    if (bytes.isEmpty()) return@withContext PickedRead(null, false, name)
    PickedRead(PickedFile(WorkRules.fileName(name, mime, stem), mime, bytes), false, name)
}

private fun readCapped(input: InputStream, limit: Long): ByteArray {
    val out = ByteArrayOutputStream()
    val buf = ByteArray(64 * 1024)
    var total = 0L
    while (total < limit) {
        val n = input.read(buf, 0, minOf(buf.size.toLong(), limit - total).toInt())
        if (n < 0) break
        out.write(buf, 0, n)
        total += n
    }
    return out.toByteArray()
}

// ── opening a file in another app ────────────────────────────────────────────

/** Copies of files opened elsewhere, in the cache only, gone when the ticket closes. */
object TicketFiles {
    private const val DIR = "ticket-files"

    fun clear(ctx: Context) {
        File(ctx.cacheDir, DIR).listFiles()?.forEach { it.delete() }
    }

    fun write(ctx: Context, name: String, bytes: ByteArray): Uri {
        val dir = File(ctx.cacheDir, DIR).apply { mkdirs() }
        val f = File(dir, WorkRules.fileName(name, null, "file"))
        f.writeBytes(bytes)
        return FileProvider.getUriForFile(ctx, "${ctx.packageName}.files", f)
    }
}


/** The personal screens Lavoro's «Altro» opens (SPEC §131: no section disappears in Lavoro), Android's own ones. */
fun androidWorkScreens(app: BrainServices) = io.github.enricof64.eri.brainshell.work.WorkScreens(
    more = { onPick -> io.github.enricof64.eri.ui.sections.MoreScreen(onPick = onPick) },
    memories = { space -> io.github.enricof64.eri.ui.sections.MemoriesScreen(space = space) },
    journal = { space -> io.github.enricof64.eri.ui.sections.JournalScreen(space = space) },
    // Sistema → Spazi, opened on this space: members, invitations, projects, connections, settings
    members = { space ->
        val vm = androidx.lifecycle.viewmodel.compose.viewModel { io.github.enricof64.eri.ui.spaces.SpacesViewModel(app) }
        androidx.compose.runtime.LaunchedEffect(space) { vm.controller.open(space) }
        androidx.compose.runtime.DisposableEffect(space) { onDispose { vm.controller.close() } }
        io.github.enricof64.eri.ui.spaces.SpacesScreen()
    },
)
