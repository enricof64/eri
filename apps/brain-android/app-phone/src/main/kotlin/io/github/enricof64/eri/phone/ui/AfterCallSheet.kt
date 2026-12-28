// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.ui

import android.Manifest
import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.defaultMinSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.rounded.Stop
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.assist.voice.ServerDictation
import io.github.enricof64.eri.phone.data.AudioNoteRecorder
import io.github.enricof64.eri.phone.data.NoteCall
import io.github.enricof64.eri.phone.data.PostCallHost
import io.github.enricof64.eri.phone.domain.NoteMode
import io.github.enricof64.eri.phone.domain.Outcome
import io.github.enricof64.eri.phone.domain.PostCall
import io.github.enricof64.eri.phone.domain.PostCallEvent
import io.github.enricof64.eri.phone.domain.PostCallState
import io.github.enricof64.eri.shared.assist.voice.DictationError
import io.github.enricof64.eri.shared.assist.voice.DictationState
import kotlinx.coroutines.flow.MutableStateFlow
import io.github.enricof64.eri.shared.assist.voice.DictationPhase
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainSegmented
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.phone.resources.Res
import io.github.enricof64.eri.phone.resources.*
import org.jetbrains.compose.resources.stringResource
import java.io.File

/**
 * «Dopo la chiamata» (SPEC after-call note, extends §189.6): the note about the call just ended, three ways, one at a time —
 * type it, dictate it with the words appearing live (ERI's own streamed speech-to-text, the session ERI Note and ERI Task share),
 * or leave a voice note the SERVER transcribes in the background. Saving writes to the on-phone outbox and returns at once; the
 * upload happens when the network allows ([PostCallHost.save]). The popup says where the note will land and never nags: «Not now»
 * (or swiping it away) closes it for good.
 *
 * Layout for one hand: the sheet sits at the bottom, the primary action is the widest control at the very bottom edge, every
 * target is at least 48 dp, the chips wrap instead of scrolling sideways. [contactKnown] = null while the contact is still being
 * looked up: the popup is already usable and the «where it goes» line fills in when the answer arrives.
 */
@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
fun AfterCallSheet(
    who: String,
    call: NoteCall,
    contactKnown: Boolean?,
    host: PostCallHost,
    onDismiss: () -> Unit,
) {
    val c = BrainTheme.colors
    val ctx = LocalContext.current
    var st by remember { mutableStateOf(PostCallState()) }
    fun send(e: PostCallEvent) { st = PostCall.reduce(st, e) }

    var audio by remember { mutableStateOf<Pair<File, Long>?>(null) }
    var recFile by remember { mutableStateOf<File?>(null) }
    var elapsedMs by remember { mutableLongStateOf(0L) }
    var level by remember { mutableStateOf(0f) }
    var message by remember { mutableStateOf<String?>(null) }
    var saving by remember { mutableStateOf(false) }

    // built on first use, not when the popup opens: the sheet appears the moment the call ends, and the speech session / recorder
    // objects (microphone capture, live socket opener) are not needed to show it
    var dict by remember { mutableStateOf<ServerDictation?>(null) }
    var recorderOrNull by remember { mutableStateOf<AudioNoteRecorder?>(null) }
    fun dictation(): ServerDictation = dict ?: host.newDictation { t -> send(PostCallEvent.DictationText(t)) }.also { dict = it }
    fun recorder(): AudioNoteRecorder = recorderOrNull ?: host.newRecorder().also { recorderOrNull = it }
    DisposableEffect(Unit) {
        onDispose {
            dict?.close()
            recorderOrNull?.let { if (it.running) it.cancel() }
            // a recording that was never saved leaves nothing behind
            if (st.closed != PostCallState.Closed.SAVED) host.discardAudio(audio?.first ?: recFile)
        }
    }

    val dstate by remember(dict) { dict?.state ?: MutableStateFlow(DictationState()) }.collectAsStateWithLifecycle()
    LaunchedEffect(dstate.phase) {
        if (dstate.phase != DictationPhase.IDLE) { if (!st.dictating) send(PostCallEvent.DictationStarted) }
        else if (st.dictating) send(PostCallEvent.DictationStopped)
    }
    LaunchedEffect(dstate.partial) { send(PostCallEvent.DictationPartial(dstate.partial)) }
    val errNoSpeech = stringResource(Res.string.after_dictate_no_speech)
    val errOffline = stringResource(Res.string.after_dictate_offline)
    val errFailed = stringResource(Res.string.after_dictate_failed)
    val errMic = stringResource(Res.string.after_dictate_mic)
    LaunchedEffect(dstate.error) {
        dstate.error?.let { e ->
            message = when (e) {
                DictationError.NO_SPEECH -> errNoSpeech
                DictationError.OFFLINE -> errOffline
                DictationError.MIC -> errMic
                else -> errFailed
            }
            dict?.clearError()
        }
    }

    // the level meter and the clock of a voice note
    LaunchedEffect(st.recording) {
        while (st.recording) { elapsedMs = recorder().elapsedMs(); level = recorder().level(); kotlinx.coroutines.delay(120) }
        level = 0f
    }

    val micDenied = stringResource(Res.string.after_mic_denied)
    val recFailed = stringResource(Res.string.after_audio_failed)
    var afterMic by remember { mutableStateOf<(() -> Unit)?>(null) }
    val micLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        val go = afterMic; afterMic = null
        if (ok) go?.invoke() else message = micDenied
    }
    fun withMic(go: () -> Unit) {
        if (ctx.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == android.content.pm.PackageManager.PERMISSION_GRANTED) go()
        else { afterMic = go; micLauncher.launch(Manifest.permission.RECORD_AUDIO) }
    }

    fun toggleDictation() = withMic { message = null; dictation().toggle() }
    fun toggleRecording() = withMic {
        message = null
        if (st.recording) {
            val r = recorder().stop()
            if (r == null) { send(PostCallEvent.RecordingStopped(0)); message = recFailed }
            else { audio = r; send(PostCallEvent.RecordingStopped(r.second)) }
        } else {
            host.discardAudio(audio?.first); audio = null
            val f = host.newAudioFile()
            if (recorder().start(f)) { recFile = f; send(PostCallEvent.RecordingStarted) } else message = recFailed
        }
    }

    val savedOnline = stringResource(Res.string.after_saved_online, assistantLabel())
    val savedOffline = stringResource(Res.string.after_saved_offline)
    fun save() {
        val payload = PostCall.payload(st) ?: return
        if (saving) return
        saving = true
        if (!payload.hasAudio) { host.discardAudio(audio?.first); audio = null }
        host.save(call, payload, audio.takeIf { payload.hasAudio }) { online ->
            Toast.makeText(ctx, if (online) savedOnline else savedOffline, Toast.LENGTH_SHORT).show()
            send(PostCallEvent.Save)
            onDismiss()
        }
    }
    fun skip() { send(PostCallEvent.Skip); onDismiss() }

    val modes = listOf(NoteMode.TYPE, NoteMode.DICTATE, NoteMode.AUDIO)
    val busyInput = st.recording || dstate.phase != DictationPhase.IDLE

    ModalBottomSheet(::skip, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true), containerColor = c.bg, contentColor = c.t1) {
        Column(
            Modifier.fillMaxWidth().navigationBarsPadding().imePadding().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                EriOrb(size = 32.dp, style = OrbStyle.Status, animate = false)
                Column {
                    Text(stringResource(Res.string.after_title), style = BrainType.cardTitle, color = c.t1)
                    Text(who, style = BrainType.meta, color = c.t3, maxLines = 1)
                }
            }
            // where the note will land: said before anything is typed, and filled in once the contact lookup answers
            Text(
                when (contactKnown) {
                    true -> stringResource(Res.string.after_where_contact, who)
                    false -> stringResource(Res.string.after_where_brain, who)
                    null -> stringResource(Res.string.after_where_checking, who)
                },
                style = BrainType.meta, color = c.t2,
            )
            BrainSegmented(
                modes.map { stringResource(when (it) {
                    NoteMode.TYPE -> Res.string.after_mode_type
                    NoteMode.DICTATE -> Res.string.after_mode_dictate
                    NoteMode.AUDIO -> Res.string.after_mode_audio
                }) },
                modes.indexOf(st.mode),
                { i ->
                    // leaving dictation ends it (the session transcribes what it has); a recording must be stopped first
                    if (modes[i] != NoteMode.DICTATE && dstate.phase != DictationPhase.IDLE) dict?.toggle()
                    send(PostCallEvent.SetMode(modes[i]))
                },
                height = 48.dp, enabled = !st.recording,
            )

            when (st.mode) {
                NoteMode.TYPE, NoteMode.DICTATE -> {
                    if (st.mode == NoteMode.DICTATE) DictateControl(
                        phase = dstate.phase, level = dstate.level, onToggle = ::toggleDictation,
                    )
                    OutlinedTextField(
                        st.text, { send(PostCallEvent.Type(it)) }, Modifier.fillMaxWidth().heightIn(min = 120.dp),
                        placeholder = { Text(stringResource(Res.string.after_hint)) },
                        keyboardOptions = KeyboardOptions(imeAction = ImeAction.Default),
                    )
                    // the live, tentative words: muted, never in the field until they are final
                    if (st.mode == NoteMode.DICTATE) {
                        Text(
                            st.partial.ifBlank { stringResource(Res.string.after_dictate_hint) },
                            style = BrainType.bodySmall, color = if (st.partial.isBlank()) c.t3 else c.t2,
                            modifier = Modifier.fillMaxWidth().defaultMinSize(minHeight = 24.dp),
                        )
                    }
                }
                NoteMode.AUDIO -> AudioControl(
                    recording = st.recording, ready = st.audioReady, ms = if (st.recording) elapsedMs else st.audioMs, level = level,
                    onToggle = ::toggleRecording,
                    onDiscard = { host.discardAudio(audio?.first); audio = null; send(PostCallEvent.DiscardAudio) },
                )
            }
            message?.let { Text(it, style = BrainType.label, color = c.rose) }

            Text(stringResource(Res.string.after_chips_title), style = BrainType.meta, color = c.t3)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Outcome.entries.forEach { o ->
                    OutcomeChip(
                        stringResource(when (o) {
                            Outcome.CALLBACK -> Res.string.after_chip_callback
                            Outcome.SEND_DOCUMENT -> Res.string.after_chip_document
                            Outcome.SET_APPOINTMENT -> Res.string.after_chip_appointment
                            Outcome.NONE -> Res.string.after_chip_none
                        }),
                        selected = st.outcome == o, onClick = { send(PostCallEvent.PickOutcome(o)) },
                    )
                }
            }

            // primary action at the bottom edge, the widest thing in reach of the thumb; «Not now» beside it, equally big, never nagging
            Row(Modifier.fillMaxWidth().padding(top = 4.dp), verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                BrainButton(stringResource(Res.string.after_skip), ::skip, Modifier.weight(0.45f), filled = false, height = 56.dp)
                BrainButton(stringResource(Res.string.after_save), ::save, Modifier.weight(0.55f), icon = Icons.Rounded.Check, height = 56.dp,
                    enabled = PostCall.canSave(st) && !saving && !busyInput)
            }
            Spacer(Modifier.size(12.dp))
        }
    }
}

@Composable
private fun OutcomeChip(label: String, selected: Boolean, onClick: () -> Unit) {
    val c = BrainTheme.colors
    Surface(
        onClick = onClick, shape = CircleShape,
        color = if (selected) c.t1 else c.s2,
        border = if (selected) null else BorderStroke(1.dp, c.line2),
        modifier = Modifier.defaultMinSize(minHeight = 48.dp),
    ) {
        Box(Modifier.padding(horizontal = 18.dp, vertical = 12.dp), contentAlignment = Alignment.Center) {
            Text(label, style = BrainType.label, color = if (selected) c.bg else c.t1, maxLines = 1)
        }
    }
}

@Composable
private fun DictateControl(phase: DictationPhase, level: Float, onToggle: () -> Unit) {
    val c = BrainTheme.colors
    val active = phase == DictationPhase.RECORDING
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp)) {
        BigRound(if (active) Icons.Rounded.Stop else Icons.Rounded.Mic, active, 64, onToggle, level)
        Text(
            stringResource(when (phase) {
                DictationPhase.IDLE -> Res.string.after_dictate_start
                DictationPhase.RECORDING -> Res.string.after_dictate_listening
                DictationPhase.TRANSCRIBING -> Res.string.after_dictate_transcribing
            }),
            style = BrainType.label, color = c.t1,
        )
    }
}

@Composable
private fun AudioControl(recording: Boolean, ready: Boolean, ms: Long, level: Float, onToggle: () -> Unit, onDiscard: () -> Unit) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp)) {
            BigRound(if (recording) Icons.Rounded.Stop else Icons.Rounded.Mic, recording, 72, onToggle, level)
            Column(Modifier.weight(1f)) {
                Text(
                    when {
                        recording -> clock(ms)
                        ready -> stringResource(Res.string.after_audio_recorded, clock(ms))
                        else -> stringResource(Res.string.after_audio_record)
                    },
                    style = BrainType.cardTitle, color = c.t1,
                )
                if (ready && !recording) Text(stringResource(Res.string.after_audio_again), style = BrainType.meta, color = c.t3)
                if (recording) Text(stringResource(Res.string.after_audio_stop), style = BrainType.meta, color = c.t3)
            }
            if (ready && !recording) Box(
                Modifier.size(48.dp).clip(CircleShape).clickable(onClick = onDiscard), contentAlignment = Alignment.Center,
            ) { Icon(Icons.Rounded.Delete, stringResource(Res.string.after_audio_discard), tint = c.t2) }
        }
        Text(stringResource(Res.string.after_audio_hint, assistantLabel()), style = BrainType.meta, color = c.t3)
    }
}

/** A big round button; while [active] it breathes with the microphone level. */
@Composable
private fun BigRound(icon: androidx.compose.ui.graphics.vector.ImageVector, active: Boolean, size: Int, onClick: () -> Unit, level: Float) {
    val c = BrainTheme.colors
    Box(Modifier.size((size + 8).dp), contentAlignment = Alignment.Center) {
        if (active) Box(Modifier.size((size + 8 * level.coerceIn(0f, 1f)).dp).clip(CircleShape).background(c.rose.copy(alpha = 0.25f)))
        Box(
            Modifier.size(size.dp).clip(CircleShape).background(if (active) c.rose else c.t1).clickable(onClick = onClick),
            contentAlignment = Alignment.Center,
        ) { Icon(icon, null, tint = c.bg, modifier = Modifier.size((size / 2).dp)) }
    }
}

private fun clock(ms: Long): String {
    val s = ms / 1000
    return "%d:%02d".format(s / 60, s % 60)
}
