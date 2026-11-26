package io.github.enricof64.eri.ui.sections

import io.github.enricof64.eri.ui.AppText
import io.github.enricof64.eri.R
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.media.MediaRecorder
import android.net.Uri
import android.provider.OpenableColumns
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.Send
import androidx.compose.material.icons.rounded.AudioFile
import androidx.compose.material.icons.rounded.AutoStories
import androidx.compose.material.icons.rounded.GraphicEq
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.rounded.Stop
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledIconButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.IconButtonDefaults
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.AppContainer
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.model.JournalAudioResult
import io.github.enricof64.eri.shared.model.JournalCreate
import io.github.enricof64.eri.shared.model.JournalDay
import io.github.enricof64.eri.shared.model.JournalDays
import io.github.enricof64.eri.shared.model.JournalLine
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space
import io.github.enricof64.eri.ui.today.ItFormat
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import org.jetbrains.compose.resources.stringResource
import org.jetbrains.compose.resources.pluralStringResource
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.brainshell.sections.SectionHeader
import io.github.enricof64.eri.brainshell.sections.SnackMessage

data class JournalUi(
    val days: Load<List<JournalDay>> = Load.Loading,
    val saving: Boolean = false,
    /** Caricamento del diario vocale in corso (STT + analisi: fino a ~1 min). */
    val uploading: Boolean = false,
    val lastVoice: JournalAudioResult? = null,
    val message: String? = null,
)

/** [space] = the work space this view reads (the Lavoro shell's «Diario», SPEC §131); null = personal. */
class JournalViewModel(app: AppContainer, private val space: String? = null) : SectionViewModel(app) {
    private val _state = MutableStateFlow(JournalUi())
    val state: StateFlow<JournalUi> = _state.asStateFlow()

    init { reload() }
    override fun onProfileChanged() { _state.value = JournalUi(); reload() }

    fun reload() {
        val prev = _state.value.days as? Load.Ok
        _state.update { it.copy(days = prev?.copy(refreshing = true) ?: Load.Loading) }
        viewModelScope.launch {
            val r = try {
                Load.Ok(JournalDays.group(repo.api(space).journal(limit = 120)))
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                e.toErr(AppText.s(R.string.journal_unavailable))
            }
            _state.update { it.copy(days = r) }
        }
    }

    fun addText(text: String, onDone: () -> Unit) {
        _state.update { it.copy(saving = true) }
        guard({ msg -> _state.update { it.copy(saving = false, message = msg) } }) {
            repo.api(space).addJournal(JournalCreate(text.trim()))
            _state.update { it.copy(saving = false, message = AppText.s(R.string.journal_noted)) }
            onDone()
            reload()
        }
    }

    fun uploadVoice(bytes: ByteArray, filename: String, mime: String) {
        _state.update { it.copy(uploading = true, lastVoice = null) }
        guard({ msg -> _state.update { it.copy(uploading = false, message = AppText.s(R.string.journal_voice_not_saved, msg)) } }) {
            val r = repo.api(space).addJournalAudio(bytes, filename, mime)
            _state.update { it.copy(uploading = false, lastVoice = r) }
            reload()
        }
    }

    fun dismissVoice() = _state.update { it.copy(lastVoice = null) }
    fun consumeMessage() = _state.update { it.copy(message = null) }
}

/** Registratore AAC/M4A: piccolo, e mem0-api lo trascrive senza conversioni. */
private class DiaryRecorder(private val context: Context) {
    private var rec: MediaRecorder? = null
    var file: File? = null
        private set

    fun start() {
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
    }

    /** 0..1, per il misuratore di livello. */
    fun level(): Float = (rec?.maxAmplitude ?: 0) / 32767f

    fun stop(): File? {
        val r = rec ?: return null
        rec = null
        return try { r.stop(); file } catch (_: RuntimeException) { file?.delete(); null } finally { r.release() }
    }

    fun cancel() { stop()?.delete() }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun JournalScreen(space: String? = null) {
    val ctx = LocalContext.current
    val app = ctx.container
    val vm = viewModel(key = "journal-${space.orEmpty()}") { JournalViewModel(app, space) }
    val ui by vm.state.collectAsStateWithLifecycle()
    SnackMessage(ui.message, vm::consumeMessage)

    Column(Modifier.fillMaxSize()) {
        SectionHeader(stringResource(Res.string.section_journal), stringResource(Res.string.journal_subtitle))
        Composer(ui, vm)
        AnimatedVisibility(ui.uploading || ui.lastVoice != null) { VoiceResult(ui, vm::dismissVoice) }
        LoadBox(ui.days, onRetry = vm::reload) { days, refreshing ->
            PullToRefreshBox(isRefreshing = refreshing, onRefresh = vm::reload, modifier = Modifier.fillMaxSize()) {
                if (days.isEmpty()) EmptyHint(Icons.Rounded.AutoStories, stringResource(Res.string.journal_empty))
                else LazyColumn(Modifier.fillMaxSize(), contentPadding = ListBottomPadding) {
                    days.forEach { day ->
                        item(key = "h-${day.date}") { DayHeader(day.date) }
                        items(day.entries, key = { it.id }) { JournalCard(it) }
                    }
                }
            }
        }
    }
}

@Composable
private fun Composer(ui: JournalUi, vm: JournalViewModel) {
    val ctx = LocalContext.current
    val res = androidx.compose.ui.platform.LocalResources.current
    var text by rememberSaveable { mutableStateOf("") }
    var recording by remember { mutableStateOf(false) }
    var level by remember { mutableFloatStateOf(0f) }
    var startedAt by remember { mutableLongStateOf(0L) }
    var elapsed by remember { mutableLongStateOf(0L) }
    val recorder = remember { DiaryRecorder(ctx.applicationContext) }
    DisposableEffect(Unit) { onDispose { recorder.cancel() } }

    fun startRec() {
        try {
            recorder.start(); recording = true; startedAt = System.currentTimeMillis()
        } catch (e: Exception) {
            android.widget.Toast.makeText(ctx, res.getString(R.string.journal_mic_unavailable, e.message.orEmpty()), android.widget.Toast.LENGTH_SHORT).show()
        }
    }

    val micPermission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        if (ok) startRec()
        else android.widget.Toast.makeText(ctx, res.getString(R.string.journal_mic_needed), android.widget.Toast.LENGTH_SHORT).show()
    }
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.GetContent()) { uri: Uri? ->
        if (uri != null) vm.viewModelScope.launch {
            val picked = withContext(Dispatchers.IO) { readUri(ctx, uri) }
            if (picked == null) android.widget.Toast.makeText(ctx, res.getString(R.string.journal_file_bad), android.widget.Toast.LENGTH_SHORT).show()
            else vm.uploadVoice(picked.first, picked.second, picked.third)
        }
    }

    LaunchedEffect(recording) {
        while (recording && isActive) {
            level = recorder.level(); elapsed = System.currentTimeMillis() - startedAt
            delay(80)
        }
    }

    Surface(
        shape = MaterialTheme.shapes.large,
        color = MaterialTheme.colorScheme.surfaceContainerLow,
        modifier = Modifier.fillMaxWidth().padding(horizontal = Space.gutter, vertical = Space.sm),
    ) {
        Column(Modifier.padding(Space.md)) {
            if (recording) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Icon(Icons.Rounded.GraphicEq, null, tint = BrainTheme.colors.rose)
                    Spacer(Modifier.width(Space.sm))
                    Text(stringResource(R.string.journal_recording, elapsed / 60000, (elapsed / 1000) % 60), style = MaterialTheme.typography.titleSmall, modifier = Modifier.weight(1f))
                    TextButton(onClick = { recorder.cancel(); recording = false }) { Text(stringResource(Res.string.action_cancel)) }
                    FilledIconButton(
                        onClick = {
                            recording = false
                            val f = recorder.stop()
                            if (f != null && f.length() > 0) vm.viewModelScope.launch {
                                val bytes = withContext(Dispatchers.IO) { f.readBytes().also { f.delete() } }
                                vm.uploadVoice(bytes, f.name, "audio/mp4")
                            }
                        },
                        colors = IconButtonDefaults.filledIconButtonColors(containerColor = BrainTheme.colors.rose),
                    ) { Icon(Icons.Rounded.Stop, stringResource(Res.string.journal_stop_send)) }
                }
                LinearProgressIndicator(progress = { level.coerceIn(0f, 1f) }, modifier = Modifier.fillMaxWidth().padding(top = Space.sm), color = BrainTheme.colors.rose)
            } else {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    OutlinedTextField(
                        text, { text = it }, placeholder = { Text(stringResource(Res.string.journal_placeholder)) },
                        modifier = Modifier.weight(1f), maxLines = 5,
                        colors = OutlinedTextFieldDefaults.colors(unfocusedBorderColor = MaterialTheme.colorScheme.outlineVariant),
                    )
                    Spacer(Modifier.width(Space.xs))
                    if (text.isNotBlank()) {
                        if (ui.saving) CircularProgressIndicator(Modifier.size(28.dp).padding(4.dp))
                        else IconButton(onClick = { vm.addText(text) { text = "" } }) { Icon(Icons.AutoMirrored.Rounded.Send, stringResource(Res.string.action_save), tint = MaterialTheme.colorScheme.primary) }
                    } else {
                        IconButton(onClick = { picker.launch("audio/*") }, enabled = !ui.uploading) { Icon(Icons.Rounded.AudioFile, stringResource(Res.string.journal_upload_audio)) }
                        FilledIconButton(
                            onClick = {
                                if (ContextCompat.checkSelfPermission(ctx, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) startRec()
                                else micPermission.launch(Manifest.permission.RECORD_AUDIO)
                            },
                            enabled = !ui.uploading,
                        ) { Icon(Icons.Rounded.Mic, stringResource(R.string.journal_voice)) }
                    }
                }
            }
        }
    }
}

private const val MAX_AUDIO = 25 * 1024 * 1024

/** (byte, nome, mime) di un file scelto dall'utente, o null se troppo grande/illeggibile. */
private fun readUri(ctx: Context, uri: Uri): Triple<ByteArray, String, String>? = runCatching {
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
    Triple(bytes, name, cr.getType(uri) ?: "application/octet-stream")
}.getOrNull()

@Composable
private fun VoiceResult(ui: JournalUi, onDismiss: () -> Unit) {
    Surface(
        shape = MaterialTheme.shapes.large,
        color = MaterialTheme.colorScheme.tertiaryContainer.copy(alpha = 0.5f),
        modifier = Modifier.fillMaxWidth().padding(horizontal = Space.gutter, vertical = Space.xs),
    ) {
        Column(Modifier.padding(Space.lg)) {
            if (ui.uploading) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp)
                    Spacer(Modifier.width(Space.md))
                    Text(stringResource(Res.string.journal_transcribing), style = MaterialTheme.typography.bodyMedium)
                }
            } else ui.lastVoice?.let { r ->
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(stringResource(Res.string.journal_voice_saved), style = MaterialTheme.typography.titleSmall, modifier = Modifier.weight(1f))
                    TextButton(onClick = onDismiss) { Text(stringResource(Res.string.action_ok)) }
                }
                Text(r.transcript, style = MaterialTheme.typography.bodyMedium)
                Row(horizontalArrangement = Arrangement.spacedBy(Space.sm), modifier = Modifier.padding(top = Space.sm)) {
                    r.analysis?.mood?.let { Tag(it, BrainTheme.colors.lilac) }
                    if (r.factsStored > 0) Tag(pluralStringResource(Res.plurals.journal_facts, r.factsStored, r.factsStored), BrainTheme.colors.aqua)
                }
            }
        }
    }
}

@Composable
private fun DayHeader(date: String) {
    val label = runCatching { ItFormat.longDate(date) }.getOrDefault(date)
    val todayWord = stringResource(R.string.relday_today)
    val yesterdayWord = stringResource(R.string.relday_yesterday)
    val rel = ItFormat.relativeDay(date).takeIf { it == todayWord || it == yesterdayWord }
    Row(Modifier.fillMaxWidth().padding(start = Space.gutter, end = Space.gutter, top = Space.lg, bottom = Space.xs), verticalAlignment = Alignment.CenterVertically) {
        Text(label, style = MaterialTheme.typography.titleSmall, color = BrainTheme.colors.t1)
        rel?.let { Spacer(Modifier.width(Space.sm)); Tag(it, BrainTheme.colors.t3) }
    }
}

@Composable
private fun JournalCard(e: JournalLine) {
    Row(Modifier.fillMaxWidth().padding(horizontal = Space.gutter, vertical = Space.xs).widthIn(max = 900.dp)) {
        Box(Modifier.padding(top = 6.dp).size(8.dp).clip(CircleShape).background(if (e.isVoice) BrainTheme.colors.lilac else MaterialTheme.colorScheme.outline))
        Spacer(Modifier.width(Space.md))
        Column(Modifier.weight(1f)) {
            e.summary?.let { Text(it, style = MaterialTheme.typography.titleSmall) }
            Text(e.text, style = MaterialTheme.typography.bodyMedium, color = if (e.summary != null) MaterialTheme.colorScheme.onSurfaceVariant else MaterialTheme.colorScheme.onSurface)
            Row(horizontalArrangement = Arrangement.spacedBy(Space.sm), modifier = Modifier.padding(top = 4.dp)) {
                if (e.isVoice) Tag(stringResource(Res.string.journal_voice_tag), BrainTheme.colors.lilac)
                e.mood?.let { Tag(it, BrainTheme.colors.amber) }
                e.source?.takeIf { !e.isVoice && it !in setOf("brain-android", "brain-assist") }?.let { Tag(it, MaterialTheme.colorScheme.onSurfaceVariant) }
            }
            Spacer(Modifier.height(Space.sm))
        }
    }
}
