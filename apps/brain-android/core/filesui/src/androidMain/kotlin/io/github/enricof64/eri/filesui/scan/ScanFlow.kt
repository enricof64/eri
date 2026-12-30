// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui.scan

import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.wrapContentWidth
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.core.content.ContextCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import io.github.enricof64.eri.filesui.AndroidIncomingFiles
import io.github.enricof64.eri.filesui.PickedFile
import io.github.enricof64.eri.filesui.resources.Res
import io.github.enricof64.eri.filesui.resources.docscan_cancel
import io.github.enricof64.eri.filesui.resources.docscan_close
import io.github.enricof64.eri.filesui.resources.docscan_destination
import io.github.enricof64.eri.filesui.resources.docscan_discard
import io.github.enricof64.eri.filesui.resources.docscan_discard_text
import io.github.enricof64.eri.filesui.resources.docscan_discard_title
import io.github.enricof64.eri.filesui.resources.docscan_failed
import io.github.enricof64.eri.filesui.resources.docscan_from_gallery
import io.github.enricof64.eri.filesui.resources.docscan_keep
import io.github.enricof64.eri.filesui.resources.docscan_name
import io.github.enricof64.eri.filesui.resources.docscan_no_camera
import io.github.enricof64.eri.filesui.resources.docscan_perm_allow
import io.github.enricof64.eri.filesui.resources.docscan_perm_settings
import io.github.enricof64.eri.filesui.resources.docscan_perm_text
import io.github.enricof64.eri.filesui.resources.docscan_perm_title
import io.github.enricof64.eri.filesui.resources.docscan_q_high
import io.github.enricof64.eri.filesui.resources.docscan_q_small
import io.github.enricof64.eri.filesui.resources.docscan_q_standard
import io.github.enricof64.eri.filesui.resources.docscan_quality
import io.github.enricof64.eri.filesui.resources.docscan_save
import io.github.enricof64.eri.filesui.resources.docscan_saving
import io.github.enricof64.eri.filesui.resources.scan_file_prefix
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import org.jetbrains.compose.resources.stringResource
import java.io.File

private enum class Stage { CLOSED, CAMERA, EDITOR }

/**
 * The document scanner (engine choice: docs/dev/eri-files-scanner.md). Returns the function that opens it; the finished PDF is
 * handed to [onScanned] as an ordinary staged file, so the caller's upload (and its choice of space and folder) is unchanged.
 * [destinationLabel] is only shown on the final "name it" step so the person sees where the file will go.
 */
@Composable
internal fun rememberDocumentScanFlow(destinationLabel: String? = null, onScanned: (PickedFile) -> Unit): () -> Unit {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val store = remember { ScanStore(context) }
    var session by remember { mutableStateOf(store.load()) }
    // a scan in progress (photos in the cache folder) survives a rotation and the process being killed: the stage is saved too
    var stage by rememberSaveable { mutableStateOf(Stage.CLOSED) }
    var selected by rememberSaveable { mutableStateOf(0) }
    var retake by rememberSaveable { mutableStateOf(-1) }
    var askedOnce by rememberSaveable { mutableStateOf(false) }
    var granted by remember { mutableStateOf(hasCamera(context)) }
    var confirmDiscard by remember { mutableStateOf(false) }
    var naming by rememberSaveable { mutableStateOf(false) }
    var saving by remember { mutableStateOf(false) }
    var failed by remember { mutableStateOf(false) }
    val lock = remember { Mutex() }
    // load the native detector now, off the main thread: the first live frame should not wait for it
    LaunchedEffect(Unit) { withContext(Dispatchers.IO) { ScanEngine.detector } }
    val prefix = stringResource(Res.string.scan_file_prefix)

    val version = remember { longArrayOf(0L) }
    fun update(s: ScanSession) { session = s; val v = ++version[0]; scope.launch(Dispatchers.IO) { store.save(s, v) } }
    fun finish() { stage = Stage.CLOSED; naming = false; retake = -1; session = ScanSession(); selected = 0; scope.launch(Dispatchers.IO) { store.clear() } }

    /** A photo file arrived (camera or gallery): find the sheet, then append the page or replace the retaken one. */
    fun arrived(file: File, live: Quad? = null): Job {
        return scope.launch {
            lock.withLock {
                val d = withContext(Dispatchers.IO) { ScanBitmaps.detectPage(file.absolutePath, live) }
                val page = ScanPage(file.name, d.quad, needsCheck = d.needsCheck)
                val r = retake
                if (r in session.pages.indices) {
                    update(session.replace(r, page)); selected = r; retake = -1; stage = Stage.EDITOR
                } else {
                    update(session.add(page)); selected = session.pages.lastIndex
                }
            }
        }
    }

    // coming back from the system settings with the camera now allowed
    val owner = remember(context) { context.findOwner() }
    DisposableEffect(owner) {
        val obs = LifecycleEventObserver { _, e -> if (e == Lifecycle.Event.ON_RESUME) granted = hasCamera(context) }
        owner?.lifecycle?.addObserver(obs)
        onDispose { owner?.lifecycle?.removeObserver(obs) }
    }
    val askCamera = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted = it }
    val gallery = rememberLauncherForActivityResult(ActivityResultContracts.GetMultipleContents()) { uris ->
        if (uris.isEmpty()) return@rememberLauncherForActivityResult
        scope.launch {
            for (u in uris) {
                val f = withContext(Dispatchers.IO) { copyIn(context, u, store.newPageFile()) } ?: continue
                arrived(f).join()   // one at a time: the next copy starts after this page is in the session
            }
            if (stage == Stage.CAMERA && retake >= 0) stage = Stage.EDITOR
        }
    }
    LaunchedEffect(stage) {
        if (stage == Stage.CAMERA && !granted && !askedOnce && cameraExists(context)) { askedOnce = true; askCamera.launch(Manifest.permission.CAMERA) }
    }

    if (stage != Stage.CLOSED) Dialog(
        onDismissRequest = {
            when {
                stage == Stage.CAMERA && session.pages.isNotEmpty() -> { retake = -1; stage = Stage.EDITOR }
                stage == Stage.CAMERA -> finish()
                else -> confirmDiscard = true
            }
        },
        properties = DialogProperties(usePlatformDefaultWidth = false, dismissOnClickOutside = false),
    ) {
        Surface(Modifier.fillMaxSize()) {
            when (stage) {
                Stage.CAMERA -> if (granted) ScanCameraScreen(
                    pageCount = session.pages.size,
                    newFile = { store.newPageFile() },
                    onCaptured = { f, live -> arrived(f, live) },
                    onGallery = { gallery.launch("image/*") },
                    onDone = { retake = -1; stage = Stage.EDITOR },
                    onClose = { if (session.pages.isEmpty()) finish() else { retake = -1; stage = Stage.EDITOR } },
                ) else CameraOff(
                    hasCamera = cameraExists(context),
                    onAllow = { askCamera.launch(Manifest.permission.CAMERA) },
                    onSettings = { context.startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", context.packageName, null)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) },
                    onGallery = { gallery.launch("image/*") },
                    onClose = { if (session.pages.isEmpty()) finish() else { retake = -1; stage = Stage.EDITOR } },
                )
                else -> if (session.pages.isEmpty()) LaunchedEffect(Unit) { stage = Stage.CAMERA } else ScanEditorScreen(
                    store = store, session = session, selected = selected,
                    onSelect = { selected = it },
                    onSession = { s -> update(s); if (s.pages.isEmpty()) stage = Stage.CAMERA },
                    onAdd = { retake = -1; stage = Stage.CAMERA },
                    onRetake = { retake = it; stage = Stage.CAMERA },
                    onDone = { naming = true },
                    onClose = { confirmDiscard = true },
                )
            }
            if (confirmDiscard) AlertDialog(
                onDismissRequest = { confirmDiscard = false },
                title = { Text(stringResource(Res.string.docscan_discard_title)) },
                text = { Text(stringResource(Res.string.docscan_discard_text)) },
                confirmButton = { TextButton({ confirmDiscard = false; finish() }) { Text(stringResource(Res.string.docscan_discard)) } },
                dismissButton = { TextButton({ confirmDiscard = false }) { Text(stringResource(Res.string.docscan_keep)) } },
            )
            if (naming) NameDialog(
                defaultName = remember { java.util.Calendar.getInstance().let { c -> ScanNames.defaultName(prefix, c.get(java.util.Calendar.YEAR), c.get(java.util.Calendar.MONTH) + 1, c.get(java.util.Calendar.DAY_OF_MONTH), c.get(java.util.Calendar.HOUR_OF_DAY), c.get(java.util.Calendar.MINUTE)) } },
                destinationLabel = destinationLabel,
                saving = saving,
                onCancel = { if (!saving) naming = false },
                onSave = { typed, quality ->
                    saving = true
                    val shot = session
                    scope.launch {
                        val name = ScanNames.fileName(typed, prefix)
                        val staged = withContext(Dispatchers.IO) {
                            runCatching {
                                var ok = false
                                val f = AndroidIncomingFiles(context).stage(name) { ok = ScanExport.writePdf(store, shot, quality, it) }
                                if (ok) PickedFile(f.name, f.size, f.ref) else null
                            }.getOrNull()
                        }
                        saving = false
                        if (staged != null) { finish(); onScanned(staged) } else { naming = false; failed = true }
                    }
                },
            )
            if (failed) AlertDialog(
                onDismissRequest = { failed = false },
                text = { Text(stringResource(Res.string.docscan_failed)) },
                confirmButton = { TextButton({ failed = false }) { Text(stringResource(Res.string.docscan_close)) } },
            )
        }
    }
    return {
        session = store.load(sweep = true)
        selected = 0; retake = -1
        stage = if (session.pages.isEmpty()) Stage.CAMERA else Stage.EDITOR
    }
}

private fun cameraExists(c: Context) = c.packageManager.hasSystemFeature(PackageManager.FEATURE_CAMERA_ANY)
private fun hasCamera(c: Context) = ContextCompat.checkSelfPermission(c, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED

private fun copyIn(c: Context, u: Uri, out: File): File? = runCatching {
    c.contentResolver.openInputStream(u)?.use { i -> out.outputStream().use { i.copyTo(it) } } ?: return null
    if (out.length() > 0) out else null
}.getOrNull()

@Composable
private fun CameraOff(hasCamera: Boolean, onAllow: () -> Unit, onSettings: () -> Unit, onGallery: () -> Unit, onClose: () -> Unit) {
    Column(Modifier.fillMaxSize().padding(24.dp), verticalArrangement = Arrangement.Center, horizontalAlignment = Alignment.CenterHorizontally) {
        Text(stringResource(Res.string.docscan_perm_title), style = MaterialTheme.typography.titleLarge)
        Text(stringResource(if (hasCamera) Res.string.docscan_perm_text else Res.string.docscan_no_camera), Modifier.padding(vertical = 16.dp))
        if (hasCamera) {
            Button(onAllow, Modifier.fillMaxWidth()) { Text(stringResource(Res.string.docscan_perm_allow)) }
            OutlinedButton(onSettings, Modifier.fillMaxWidth().padding(top = 8.dp)) { Text(stringResource(Res.string.docscan_perm_settings)) }
        }
        OutlinedButton(onGallery, Modifier.fillMaxWidth().padding(top = 8.dp)) { Text(stringResource(Res.string.docscan_from_gallery)) }
        TextButton(onClose, Modifier.padding(top = 8.dp)) { Text(stringResource(Res.string.docscan_close)) }
    }
}

@Composable
private fun NameDialog(defaultName: String, destinationLabel: String?, saving: Boolean, onCancel: () -> Unit, onSave: (String, ScanQuality) -> Unit) {
    var name by rememberSaveable { mutableStateOf(defaultName) }
    var q by rememberSaveable { mutableStateOf(ScanQuality.STANDARD) }
    AlertDialog(
        onDismissRequest = onCancel,
        title = { Text(stringResource(Res.string.docscan_save)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                if (saving) {
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                        CircularProgressIndicator(Modifier.wrapContentWidth()); Text(stringResource(Res.string.docscan_saving))
                    }
                } else {
                    OutlinedTextField(name, { name = it }, label = { Text(stringResource(Res.string.docscan_name)) }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    Text(stringResource(Res.string.docscan_quality), style = MaterialTheme.typography.labelLarge)
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        for ((v, label) in listOf(ScanQuality.HIGH to Res.string.docscan_q_high, ScanQuality.STANDARD to Res.string.docscan_q_standard, ScanQuality.SMALL to Res.string.docscan_q_small))
                            FilterChip(q == v, { q = v }, { Text(stringResource(label)) })
                    }
                    if (destinationLabel != null) Text(stringResource(Res.string.docscan_destination, destinationLabel))
                }
            }
        },
        confirmButton = { TextButton({ onSave(name, q) }, enabled = !saving) { Text(stringResource(Res.string.docscan_save)) } },
        dismissButton = { TextButton(onCancel, enabled = !saving) { Text(stringResource(Res.string.docscan_cancel)) } },
    )
}
