// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.sections

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.media.MediaRecorder
import android.net.Uri
import android.provider.OpenableColumns
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.platform.LocalContext
import androidx.core.content.ContextCompat
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.AppContainer
import io.github.enricof64.eri.brainshell.sections.ApiJournalBackend
import io.github.enricof64.eri.brainshell.sections.JournalController
import io.github.enricof64.eri.brainshell.sections.JournalRecorder
import io.github.enricof64.eri.brainshell.sections.PickedAudio
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.model.JournalAudioResult
import io.github.enricof64.eri.shared.model.JournalDay
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.time.LocalDate
import io.github.enricof64.eri.brainshell.sections.JournalScreen as SharedJournalScreen

/**
 * Diario is `:core:brainshell`'s `JournalScreen` (SPEC 604); this is Android's part: the view model that holds its controller, the AAC/M4A
 * recorder with its permission, and the chooser of an audio file.
 * [space] = the work space this view reads (the Lavoro shell's «Diario», SPEC §131); null = personal.
 */
class JournalViewModel(app: AppContainer, space: String? = null) : SectionViewModel(app) {
    val controller = JournalController(ApiJournalBackend("brain-android") { repo.api(space) }, viewModelScope)

    init { controller.start() }
    override fun onProfileChanged() = controller.reset()

    /** Debug design gallery and the parity shots: fixed sample data, no server. */
    internal fun preview(days: List<JournalDay>, lastVoice: JournalAudioResult? = null) = controller.preview(days, lastVoice)
}

@Composable
fun JournalScreen(space: String? = null) {
    val app = LocalContext.current.container
    val vm = viewModel(key = "journal-${space.orEmpty()}") { JournalViewModel(app, space) }
    SharedJournalScreen(vm.controller, recorder = rememberDiaryRecorder(), pickAudio = { onPicked -> rememberAudioPicker(onPicked) }, todayIso = { LocalDate.now().toString() })
}

/** Registratore AAC/M4A: piccolo, e mem0-api lo trascrive senza conversioni. */
private class DiaryRecorder(private val context: Context) : JournalRecorder {
    private var rec: MediaRecorder? = null
    private var file: File? = null

    /** Set by the screen: asks for the microphone, then calls back with the answer. */
    var askPermission: ((Boolean) -> Unit) -> Unit = { it(false) }

    override fun start(onStarted: (Boolean) -> Unit) {
        if (ContextCompat.checkSelfPermission(context, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) startNow(onStarted)
        else askPermission { ok -> if (ok) startNow(onStarted) else onStarted(false) }
    }

    private fun startNow(onStarted: (Boolean) -> Unit) {
        try {
            val f = File(context.cacheDir, "diario-${System.currentTimeMillis()}.m4a")
            val r = MediaRecorder(context).apply {
                setAudioSource(MediaRecorder.AudioSource.MIC)
                setOutputFormat(MediaRecorder.OutputFormat.MPEG_4)
                setAudioEncoder(MediaRecorder.AudioEncoder.AAC)
                setAudioSamplingRate(44_100)
                setAudioChannels(1)
                setAudioEncodingBitRate(64_000)
                setOutputFile(f.absolutePath)
                prepare()
                start()
            }
            rec = r; file = f
            onStarted(true)
        } catch (_: Exception) {
            onStarted(false)
        }
    }

    override val fileName: String get() = file?.name ?: "diario.m4a"
    override val mime: String get() = "audio/mp4"

    /** 0..1, per il misuratore di livello. */
    override fun level(): Float = (rec?.maxAmplitude ?: 0) / 32767f

    private fun finish(): File? {
        val r = rec ?: return null
        rec = null
        return try { r.stop(); file } catch (_: RuntimeException) { file?.delete(); null } finally { r.release() }
    }

    override suspend fun stop(): ByteArray? {
        val f = finish() ?: return null
        if (f.length() <= 0) return null
        return withContext(Dispatchers.IO) { f.readBytes().also { f.delete() } }
    }

    override fun cancel() { finish()?.delete() }
}

@Composable
private fun rememberDiaryRecorder(): JournalRecorder {
    val ctx = LocalContext.current
    val recorder = remember { DiaryRecorder(ctx.applicationContext) }
    val pending = remember { arrayOfNulls<(Boolean) -> Unit>(1) }
    val launcher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        val cb = pending[0]; pending[0] = null
        cb?.invoke(ok)
    }
    recorder.askPermission = { cb -> pending[0] = cb; launcher.launch(Manifest.permission.RECORD_AUDIO) }
    return recorder
}

/** «Carica un file audio»: the chooser, and the file read (bytes, name, type) off the main thread. */
@Composable
private fun rememberAudioPicker(onPicked: (PickedAudio?) -> Unit): () -> Unit {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val launcher = rememberLauncherForActivityResult(ActivityResultContracts.GetContent()) { uri: Uri? ->
        if (uri != null) scope.launch { onPicked(withContext(Dispatchers.IO) { readUri(ctx, uri) }) }
    }
    return { launcher.launch("audio/*") }
}

private const val MAX_AUDIO = JournalController.MAX_AUDIO

/** (byte, nome, mime) di un file scelto dall'utente, o null se troppo grande/illeggibile. */
private fun readUri(ctx: Context, uri: Uri): PickedAudio? = runCatching {
    val cr = ctx.contentResolver
    var name = "diario.m4a"
    var size = -1L
    cr.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE), null, null, null)?.use { c ->
        if (c.moveToFirst()) {
            c.getString(0)?.let { name = it }
            if (!c.isNull(1)) size = c.getLong(1)
        }
    }
    if (size > MAX_AUDIO) return null
    val bytes = cr.openInputStream(uri)?.use { it.readBytes() } ?: return null
    if (bytes.isEmpty() || bytes.size > MAX_AUDIO) return null
    PickedAudio(bytes, name, cr.getType(uri) ?: "application/octet-stream")
}.getOrNull()
