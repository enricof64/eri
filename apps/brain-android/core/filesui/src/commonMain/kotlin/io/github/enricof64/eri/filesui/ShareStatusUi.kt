// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.snap
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.ErrorOutline
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material.icons.rounded.InsertDriveFile
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.files.Destination
import io.github.enricof64.eri.files.FilesError
import io.github.enricof64.eri.files.IncomingFile
import io.github.enricof64.eri.files.SharePhase
import io.github.enricof64.eri.files.ShareTrack
import io.github.enricof64.eri.filesui.resources.*
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource

private val STEPS = listOf(SharePhase.RECEIVED, SharePhase.QUEUED, SharePhase.SENDING, SharePhase.DONE)

@Composable
private fun stepLabel(p: SharePhase) = stringResource(when (p) {
    SharePhase.RECEIVED -> Res.string.share_step_received
    SharePhase.QUEUED -> Res.string.share_step_queued
    SharePhase.SENDING -> Res.string.share_step_sending
    else -> Res.string.share_step_done
})

/**
 * What happens after the person chose: the files and where they go, four steps (Received, In queue, Sending, Uploaded) with the current
 * one marked by icon AND text, a progress bar fed by the upload queue, and what went wrong with a "Try again" when it stops. One live
 * line is announced to screen readers at every change. With [reduceMotion] nothing moves: the bar and the colours jump.
 */
@Composable
internal fun ShareStatus(
    env: FilesEnv, files: List<IncomingFile>, dest: Destination, jobIds: List<String>, reduceMotion: Boolean,
    onClose: () -> Unit, openFolder: ((Destination) -> Unit)?,
) {
    val uploads = env.uploads
    val jobs = uploads?.jobs?.collectAsState()?.value.orEmpty()
    var track by remember(jobIds) { mutableStateOf(ShareTrack(jobs.filter { it.localId in jobIds })) }
    LaunchedEffect(jobs) { track = track.advance(jobs.filter { it.localId in jobIds }) }
    // after a rotation the queue may have finished already: nothing of ours left in it means uploaded, as it does while we watch
    val phase = if (track.total == 0 && jobIds.isNotEmpty()) SharePhase.DONE else if (track.total == 0) SharePhase.QUEUED else track.phase
    val percent = if (phase == SharePhase.DONE) 100 else track.percent
    val progress by animateFloatAsState(percent / 100f, if (reduceMotion) snap() else tween(400), label = "share-progress")
    val offline = track.waitingForNetwork
    val live = when {
        offline -> stringResource(Res.string.share_status_network)
        else -> when (phase) {
        SharePhase.SENDING -> stringResource(Res.string.share_status_sending, percent)
        SharePhase.FAILED -> stringResource(Res.string.share_status_failed)
        else -> stepLabel(phase)
        }
    }
    Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(16.dp)) {
        // files: name and size; a few names, then "+N more"
        Surface(shape = RoundedCornerShape(Radii.card), color = MaterialTheme.colorScheme.surfaceVariant) {
            Column(Modifier.fillMaxWidth().padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                for (f in files.take(3)) Row(verticalAlignment = Alignment.CenterVertically) {
                    Icon(Icons.Rounded.InsertDriveFile, null, Modifier.size(24.dp))
                    Spacer(Modifier.width(12.dp))
                    Text(f.name, Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis, style = BrainType.body)
                    if (f.size > 0) { Spacer(Modifier.width(8.dp)); Text(FilesFormat.size(f.size), style = BrainType.bodySmall, color = BrainTheme.colors.t2) }
                }
                if (files.size > 3) Text(stringResource(Res.string.share_more_files, files.size - 3), style = BrainType.bodySmall, color = BrainTheme.colors.t2)
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Icon(Icons.Rounded.Folder, null, Modifier.size(24.dp), tint = MaterialTheme.colorScheme.primary)
                    Spacer(Modifier.width(12.dp))
                    Column {
                        Text(stringResource(Res.string.share_dest_label), style = BrainType.bodySmall, color = BrainTheme.colors.t2)
                        Text(destinationText(dest), style = BrainType.label, maxLines = 2, overflow = TextOverflow.Ellipsis)
                    }
                }
            }
        }
        // the four steps: the mark is an icon or a filled dot, never colour alone; each step also says its name
        val stepDesc = if (phase == SharePhase.FAILED) live else stringResource(Res.string.share_step_of, STEPS.indexOf(phase) + 1, STEPS.size, stepLabel(phase))
        Row(Modifier.fillMaxWidth().semantics(mergeDescendants = true) { contentDescription = stepDesc }, horizontalArrangement = Arrangement.SpaceBetween) {
            for ((i, step) in STEPS.withIndex()) {
                val reached = phase != SharePhase.FAILED && phase.ordinal >= step.ordinal || (phase == SharePhase.FAILED && step.ordinal <= SharePhase.QUEUED.ordinal)
                val current = step == phase
                StepDot(stepLabel(step), i + 1, reached, current, phase == SharePhase.DONE, reduceMotion, Modifier.weight(1f))
            }
        }
        if (phase == SharePhase.FAILED) {
            Row(verticalAlignment = Alignment.Top) {
                Icon(Icons.Rounded.ErrorOutline, null, tint = MaterialTheme.colorScheme.error)
                Spacer(Modifier.width(12.dp))
                Column {
                    Text(stringResource(Res.string.share_status_failed), style = BrainType.label, color = MaterialTheme.colorScheme.error)
                    for (j in track.failed) {
                        Text(io.github.enricof64.eri.files.FilePath.name(j.request.path), maxLines = 1, overflow = TextOverflow.Ellipsis, style = BrainType.bodySmall)
                        Text(j.lastError?.let { stringResource(errorTextResource(FilesError.Other(it, 0))) } ?: stringResource(Res.string.share_failed_generic), style = BrainType.bodySmall, color = MaterialTheme.colorScheme.error)
                    }
                }
            }
        } else {
            LinearProgressIndicator(progress = { progress }, modifier = Modifier.fillMaxWidth())
            // a full server or space keeps the file in the queue: say why, and that it tries again by itself
            track.retrying?.let { code ->
                Column(Modifier.semantics { liveRegion = LiveRegionMode.Polite }) {
                    Text(stringResource(errorTextResource(FilesError.Other(code, 0))), style = BrainType.bodySmall, color = MaterialTheme.colorScheme.error)
                    Text(stringResource(Res.string.share_status_retrying), style = BrainType.bodySmall, color = BrainTheme.colors.t2)
                }
            }
        }
        // the one line a screen reader announces at every change
        Text(live, Modifier.semantics { liveRegion = LiveRegionMode.Polite }, style = BrainType.label)
        if (phase != SharePhase.DONE && phase != SharePhase.FAILED) Text(stringResource(if (env.kickUploads != null) Res.string.share_in_started else Res.string.share_in_keep_open), style = BrainType.bodySmall, color = BrainTheme.colors.t2)
        Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            if (phase == SharePhase.FAILED && uploads != null) Button({ track.failed.forEach { uploads.retry(it.localId) }; env.kickUploads?.invoke() }, Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.retry)) }
            else if (openFolder != null) Button({ openFolder(dest) }, Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.share_open_folder)) }
            OutlinedButton(onClose, Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.close)) }
        }
    }
}

@Composable
private fun StepDot(label: String, number: Int, reached: Boolean, current: Boolean, allDone: Boolean, reduceMotion: Boolean, modifier: Modifier) {
    val fill by animateColorAsState(
        if (reached) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.surfaceVariant,
        if (reduceMotion) snap() else tween(300), label = "step-$number",
    )
    Column(modifier, horizontalAlignment = Alignment.CenterHorizontally) {
        Box(Modifier.size(28.dp).clip(CircleShape).background(fill), contentAlignment = Alignment.Center) {
            if (reached && (!current || allDone || number == 4)) Icon(Icons.Rounded.Check, null, Modifier.size(18.dp), tint = MaterialTheme.colorScheme.onPrimary)
            else Text(number.toString(), style = BrainType.bodySmall, color = if (reached) MaterialTheme.colorScheme.onPrimary else MaterialTheme.colorScheme.onSurfaceVariant)
        }
        Text(label, Modifier.padding(top = 4.dp), style = BrainType.meta, maxLines = 2, color = if (current) MaterialTheme.colorScheme.onSurface else BrainTheme.colors.t2)
    }
}
