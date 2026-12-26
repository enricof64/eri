// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.profile

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.R
import io.github.enricof64.eri.assist.voice.hasMicPermission
import io.github.enricof64.eri.assist.voice.offline.WakeWordService
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.assist.voice.offline.VoicePacks
import io.github.enricof64.eri.shared.assist.voice.wake.EnrollState
import io.github.enricof64.eri.shared.assist.voice.wake.SampleProblem
import io.github.enricof64.eri.shared.assist.voice.wake.TestState
import io.github.enricof64.eri.shared.assist.voice.wake.TuneStatus
import io.github.enricof64.eri.shared.assist.voice.wake.WakeWordReject
import io.github.enricof64.eri.ui.theme.Space

/**
 * The custom wake word made from the assistant's name (EXPERIMENTAL): set up with three takes, test it,
 * delete it, opt in to the server copy. Shown inside the voice card when the KWS pack is installed.
 * Until it is set up «Hey ERI» stays in use (nothing here changes that on its own).
 */
@Composable
fun CustomWakeWordSection(kwsReady: Boolean, wakeServiceOn: Boolean) {
    val ctx = LocalContext.current
    val voice = ctx.container.offlineVoice
    val custom = voice.customWake
    val profile by custom.profile.collectAsStateWithLifecycle()
    val state by custom.state.collectAsStateWithLifecycle()
    val test by custom.test.collectAsStateWithLifecycle()
    val busy by custom.busy.collectAsStateWithLifecycle()
    val name = custom.nameNow()
    val micBusy = busy || state is EnrollState.Recording || test is TestState.Listening

    // The wake-word service holds the microphone: pause it while this screen records or tests.
    LaunchedEffect(micBusy) {
        if (micBusy) WakeWordService.stop(ctx) else if (wakeServiceOn) WakeWordService.start(ctx)
    }

    Surface(color = MaterialTheme.colorScheme.surfaceContainerHigh, shape = MaterialTheme.shapes.medium, modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(Space.md), verticalArrangement = Arrangement.spacedBy(Space.sm)) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                Text(stringResource(R.string.wakename_title), style = MaterialTheme.typography.labelLarge)
                Surface(color = MaterialTheme.colorScheme.tertiaryContainer, shape = MaterialTheme.shapes.small) {
                    Text(
                        stringResource(R.string.wakename_experimental),
                        style = MaterialTheme.typography.labelSmall, modifier = Modifier.padding(horizontal = Space.sm),
                        color = MaterialTheme.colorScheme.onTertiaryContainer,
                    )
                }
            }
            when {
                !kwsReady -> Hint(stringResource(R.string.wakename_need_pack))
                name.isNullOrBlank() -> Hint(stringResource(R.string.wakename_need_name))
                !ctx.hasMicPermission() -> Hint(stringResource(R.string.wakename_need_mic))
                else -> Body(name, profile, state, test, micBusy)
            }
        }
    }
}

@Composable
private fun Body(
    name: String,
    profile: io.github.enricof64.eri.shared.assist.voice.wake.WakeWordProfile?,
    state: EnrollState,
    test: TestState,
    micBusy: Boolean,
) {
    val ctx = LocalContext.current
    val voice = ctx.container.offlineVoice
    val custom = voice.customWake
    val busy by custom.busy.collectAsStateWithLifecycle()
    val inUse = voice.wakeWordSpec().label

    when (val s = state) {
        is EnrollState.Idle, is EnrollState.Rejected -> {
            if (s is EnrollState.Rejected) {
                Hint(stringResource(rejectText(s.reason)), error = true)
            }
            if (profile == null) {
                Hint(stringResource(R.string.wakename_intro, name))
            } else if (!custom.isCurrent(profile)) {
                Hint(stringResource(R.string.wakename_rerecord, name, VoicePacks.WAKE_WORD.label))
            } else {
                Hint(stringResource(R.string.wakename_active, inUse))
            }
            Row(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                OutlinedButton(enabled = !micBusy, onClick = { custom.begin() }) {
                    Text(stringResource(if (profile == null) R.string.wakename_setup else R.string.wakename_redo))
                }
                if (profile != null) {
                    TextButton(onClick = { custom.delete() }) { Text(stringResource(R.string.wakename_delete)) }
                }
            }
            if (profile != null) {
                Hint(stringResource(R.string.wakename_delete_note))
                TestRow(test, inUse, micBusy) { custom.startTest(voice.wakeWordSpec()) }
            }
            if (custom.syncAvailable) {
                var on by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf(custom.optIn) }
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(stringResource(R.string.wakename_sync), style = MaterialTheme.typography.bodyMedium)
                        Hint(stringResource(R.string.wakename_sync_privacy))
                    }
                    Switch(checked = on, onCheckedChange = { on = it; custom.optIn = it })
                }
            }
            Hint(stringResource(R.string.wakename_privacy_local))
        }
        is EnrollState.NeedsConsent -> {
            Text(stringResource(R.string.wakename_consent, s.word.label), style = MaterialTheme.typography.bodySmall)
            Row(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                OutlinedButton(onClick = { custom.consent() }) { Text(stringResource(R.string.wakename_consent_ok)) }
                TextButton(onClick = { custom.cancel() }) { Text(stringResource(R.string.wakename_cancel)) }
            }
        }
        is EnrollState.Recording -> {
            Text(stringResource(R.string.wakename_take, s.index + 1, s.total, s.word.label), style = MaterialTheme.typography.bodyMedium)
            s.problem?.let { Hint(stringResource(problemText(it)), error = true) }
            Row(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                OutlinedButton(enabled = !busy, onClick = { custom.recordTake() }) {
                    Text(stringResource(if (busy) R.string.wakename_listening else R.string.wakename_record))
                }
                TextButton(enabled = !busy, onClick = { custom.cancel() }) { Text(stringResource(R.string.wakename_cancel)) }
            }
        }
        is EnrollState.Analysing -> Hint(stringResource(R.string.wakename_analysing))
        is EnrollState.Finished -> {
            val r = s.result
            Text(
                when (r.status) {
                    TuneStatus.VERIFIED -> stringResource(R.string.wakename_verified, r.hits, r.samples)
                    TuneStatus.MARGINAL -> stringResource(R.string.wakename_marginal, r.hits, r.samples)
                    TuneStatus.FAILED -> stringResource(R.string.wakename_failed, VoicePacks.WAKE_WORD.label)
                },
                style = MaterialTheme.typography.bodyMedium,
            )
            Row(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                if (r.status != TuneStatus.FAILED) {
                    OutlinedButton(onClick = { custom.adopt() }) { Text(stringResource(R.string.wakename_use)) }
                }
                OutlinedButton(onClick = { custom.restart() }) { Text(stringResource(R.string.wakename_retry)) }
                TextButton(onClick = { custom.cancel() }) { Text(stringResource(R.string.wakename_cancel)) }
            }
        }
    }
}

@Composable
private fun TestRow(test: TestState, label: String, micBusy: Boolean, onStart: () -> Unit) {
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
        OutlinedButton(enabled = !micBusy, onClick = onStart) { Text(stringResource(R.string.wakename_test)) }
        val msg = when (test) {
            TestState.Idle -> null
            is TestState.Listening -> stringResource(R.string.wakename_test_listening, label)
            is TestState.Heard -> stringResource(R.string.wakename_test_heard, test.afterMs / 1000.0)
            TestState.TimedOut -> stringResource(R.string.wakename_test_timeout)
        }
        msg?.let { Text(it, style = MaterialTheme.typography.bodySmall) }
    }
    Spacer(Modifier.height(Space.xs))
}

@Composable
private fun Hint(text: String, error: Boolean = false) {
    Text(
        text, style = MaterialTheme.typography.bodySmall,
        color = if (error) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
    )
}

private fun rejectText(r: WakeWordReject): Int = when (r) {
    WakeWordReject.EMPTY -> R.string.wakename_rej_empty
    WakeWordReject.TOO_SHORT -> R.string.wakename_rej_short
    WakeWordReject.TOO_LONG -> R.string.wakename_rej_long
    WakeWordReject.DIGITS -> R.string.wakename_rej_digits
    WakeWordReject.UNSUPPORTED_CHARS -> R.string.wakename_rej_chars
    WakeWordReject.NOT_TOKENISABLE -> R.string.wakename_rej_chars
}

private fun problemText(p: SampleProblem): Int = when (p) {
    SampleProblem.TOO_SHORT -> R.string.wakename_prob_short
    SampleProblem.TOO_LONG -> R.string.wakename_prob_long
    SampleProblem.CLIPPING -> R.string.wakename_prob_clip
    SampleProblem.NO_VOICE -> R.string.wakename_prob_none
}
