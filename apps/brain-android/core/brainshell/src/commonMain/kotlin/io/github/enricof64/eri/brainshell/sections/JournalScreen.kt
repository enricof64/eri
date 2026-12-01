// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.sections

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
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.shared.model.JournalAudioResult
import io.github.enricof64.eri.shared.model.JournalLine
import io.github.enricof64.eri.today.errorMessage
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringArrayResource
import org.jetbrains.compose.resources.stringResource
import kotlin.time.TimeSource

// Diario: the pages of the days, a field to write, the microphone and the upload of an audio file (Android's screen, SPEC 604).

/**
 * Diario. [recorder] = the microphone of the voice entry (null = none on this platform: no mic button); [pickAudio] = Android's «Upload an
 * audio file»: it makes the file chooser where the screen is drawn and gives back the action that opens it (null = no such button).
 * [todayIso] = today's date `YYYY-MM-DD`, to name «today» and «yesterday».
 */
@Composable
fun JournalScreen(
    controller: JournalController,
    recorder: JournalRecorder? = null,
    pickAudio: (@Composable (onPicked: (PickedAudio?) -> Unit) -> (() -> Unit))? = null,
    todayIso: () -> String = { SectionDates.fromEpochDay(SectionDates.localMoment(kotlin.time.Clock.System.now().epochSeconds).day) },
) {
    val ui by controller.state.collectAsStateWithLifecycle()
    LaunchedEffect(controller) { controller.start() }
    val sSaved = stringResource(Res.string.journal_noted)
    val sMic = stringResource(Res.string.journal_mic_denied)
    val sNothing = stringResource(Res.string.journal_voice_empty)
    val sFile = stringResource(Res.string.journal_file_bad)
    val notice = ui.notice
    val failed = (notice as? JournalNotice.Failed)?.let { errorMessage(it.kind) }
    val sVoiceNotSaved = if (notice is JournalNotice.Failed && notice.voice) stringResource(Res.string.journal_voice_not_saved, failed.orEmpty()) else null
    SnackMessage(
        when (notice) {
            null -> null
            JournalNotice.Saved -> sSaved
            is JournalNotice.Failed -> sVoiceNotSaved ?: failed.orEmpty()
            JournalNotice.MicDenied -> sMic
            JournalNotice.NothingRecorded -> sNothing
            JournalNotice.FileBad -> sFile
        },
        controller::noticeShown,
    )
    DisposableEffect(controller, recorder) { onDispose { controller.cancelVoice(recorder) } }

    Column(Modifier.fillMaxSize()) {
        SectionHeader(stringResource(Res.string.section_journal), stringResource(Res.string.journal_subtitle))
        Composer(ui, controller, recorder, pickAudio)
        AnimatedVisibility(ui.uploading || ui.lastVoice != null) { VoiceResult(ui, controller::dismissVoice) }
        KnowledgeBox(ui.days, onRetry = controller::reload) { days, refreshing ->
            PullToRefreshBox(isRefreshing = refreshing, onRefresh = controller::reload, modifier = Modifier.fillMaxSize()) {
                if (days.isEmpty()) EmptyHint(Icons.Rounded.AutoStories, stringResource(Res.string.journal_empty))
                else LazyColumn(Modifier.fillMaxSize(), contentPadding = ListBottomPadding) {
                    days.forEach { day ->
                        item(key = "h-${day.date}") { DayHeader(day.date, todayIso()) }
                        items(day.entries, key = { it.id }) { JournalCard(it) }
                    }
                }
            }
        }
    }
}

@Composable
private fun Composer(ui: JournalUi, controller: JournalController, recorder: JournalRecorder?, pickAudio: (@Composable (onPicked: (PickedAudio?) -> Unit) -> (() -> Unit))?) {
    var text by rememberSaveable { mutableStateOf("") }
    var level by remember { mutableFloatStateOf(0f) }
    var elapsed by remember { mutableLongStateOf(0L) }
    var seenSaved by remember { mutableIntStateOf(ui.savedCount) }
    LaunchedEffect(ui.savedCount) { if (ui.savedCount != seenSaved) { seenSaved = ui.savedCount; text = "" } }
    val openPicker = pickAudio?.invoke { controller.uploadPicked(it) }
    val rec = rememberUpdatedState(recorder)

    LaunchedEffect(ui.recording) {
        val t0 = TimeSource.Monotonic.markNow()
        while (ui.recording && isActive) {
            level = rec.value?.level() ?: 0f
            elapsed = t0.elapsedNow().inWholeMilliseconds
            delay(80)
        }
    }

    Surface(
        shape = MaterialTheme.shapes.large,
        color = MaterialTheme.colorScheme.surfaceContainerLow,
        modifier = Modifier.fillMaxWidth().padding(horizontal = Space.gutter, vertical = Space.sm),
    ) {
        Column(Modifier.padding(Space.md)) {
            if (ui.recording) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Icon(Icons.Rounded.GraphicEq, null, tint = BrainTheme.colors.rose)
                    Spacer(Modifier.width(Space.sm))
                    Text(stringResource(Res.string.jr_recording, (elapsed / 60000).toInt(), ((elapsed / 1000) % 60).toInt().toString().padStart(2, '0')), style = MaterialTheme.typography.titleSmall, modifier = Modifier.weight(1f))
                    TextButton(onClick = { controller.cancelVoice(recorder) }) { Text(stringResource(Res.string.action_cancel)) }
                    FilledIconButton(
                        onClick = { recorder?.let(controller::toggleVoice) },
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
                        else IconButton(onClick = { controller.add(text) }) { Icon(Icons.AutoMirrored.Rounded.Send, stringResource(Res.string.action_save), tint = MaterialTheme.colorScheme.primary) }
                    } else {
                        if (openPicker != null) IconButton(onClick = openPicker, enabled = !ui.uploading && !ui.saving) { Icon(Icons.Rounded.AudioFile, stringResource(Res.string.journal_upload_audio)) }
                        if (recorder != null) FilledIconButton(onClick = { controller.toggleVoice(recorder) }, enabled = !ui.uploading && !ui.saving) {
                            Icon(Icons.Rounded.Mic, stringResource(Res.string.journal_voice))
                        }
                    }
                }
            }
        }
    }
}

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
            } else ui.lastVoice?.let { r: JournalAudioResult ->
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

/** «Wednesday 26 November» / «Mercoledì 26 novembre»; a day without a date says so. */
@Composable
private fun DayHeader(date: String, todayIso: String) {
    val p = SectionDates.parts(date)
    val label = if (p == null) stringResource(Res.string.jr_undated) else {
        val wd = stringArrayResource(Res.array.jr_weekdays_long)[p.weekday]
        val mo = stringArrayResource(Res.array.kn_months_long)[p.month - 1]
        "$wd ${p.day} $mo".replaceFirstChar { it.titlecase() }
    }
    val diff = SectionDates.epochDay(date)?.let { d -> SectionDates.epochDay(todayIso)?.let { t -> d - t } }
    val rel = when (diff) { 0L -> stringResource(Res.string.jr_today); -1L -> stringResource(Res.string.jr_yesterday); else -> null }
    Row(Modifier.fillMaxWidth().padding(start = Space.gutter, end = Space.gutter, top = Space.lg, bottom = Space.xs), verticalAlignment = Alignment.CenterVertically) {
        Text(label, style = MaterialTheme.typography.titleSmall, color = BrainTheme.colors.t1)
        rel?.let { Spacer(Modifier.width(Space.sm)); Tag(it, BrainTheme.colors.t3) }
    }
}

/** The apps that write an entry themselves: the tag of where it came from is shown only for the others. */
private val OwnSources = setOf("brain-android", "brain-ios", "brain-assist")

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
                e.source?.takeIf { !e.isVoice && it !in OwnSources }?.let { Tag(it, MaterialTheme.colorScheme.onSurfaceVariant) }
            }
            Spacer(Modifier.height(Space.sm))
        }
    }
}
