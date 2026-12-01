// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.ui

import androidx.compose.runtime.Composable
import androidx.compose.ui.tooling.preview.Preview
import io.github.enricof64.eri.phone.domain.AudioRoute
import io.github.enricof64.eri.phone.domain.AudioUi
import io.github.enricof64.eri.phone.domain.CallState
import io.github.enricof64.eri.phone.domain.CallUi
import io.github.enricof64.eri.phone.domain.RecorderAvailability
import io.github.enricof64.eri.shared.model.CallerBrief
import io.github.enricof64.eri.shared.model.CallerContact
import io.github.enricof64.eri.shared.model.CallerInfo
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.ThemeMode

// Fake data only (DESIGN.md §3 "In chiamata" preview, no real numbers/names — this repo is
// public). Invented, in the format privacy-guard itself suggests (+1 555 01xx) — never a
// number or name that looks real.
private val previewBrain = CallerInfo(
    known = true,
    contact = CallerContact(
        id = "1", name = "Marco Neri", relation = "Amico",
        brief = CallerBrief(fact = "Vi siete sentiti la settimana scorsa per il trasloco.", tasks = listOf("Confermare il weekend al lago")),
    ),
)

private val previewActions = CallActions(
    answer = {}, reject = {}, rejectWithMessage = { _, _ -> }, end = {}, hold = { _, _ -> }, mute = {},
    route = {}, dtmfStart = { _, _ -> }, dtmfStop = {}, merge = {}, swap = { _, _ -> }, addCall = {},
    record = {}, recorderHelp = {}, pill = {},
)

private fun previewCall(state: CallState, connectedSecondsAgo: Long = 0) = CallUi(
    id = "1", number = "+1 555 0100", name = "Marco Neri", state = state, incoming = false,
    connectedAtMillis = if (connectedSecondsAgo > 0) System.currentTimeMillis() - connectedSecondsAgo * 1000 else 0,
    canHold = true, canMute = true,
)

@Composable
private fun CallScreenPreviewContent(
    state: CallState, connectedSecondsAgo: Long = 0, recording: Boolean = false, recordingSinceSeconds: Long = 0,
) {
    CallScreen(
        calls = listOf(previewCall(state, connectedSecondsAgo)),
        audio = AudioUi(route = AudioRoute.EARPIECE, available = setOf(AudioRoute.EARPIECE, AudioRoute.SPEAKER)),
        brain = previewBrain, lookup = null,
        recording = recording,
        recorder = RecorderAvailability.READY,
        realLevels = { null },
        actions = previewActions,
        recordingSinceMillis = if (recordingSinceSeconds > 0) System.currentTimeMillis() - recordingSinceSeconds * 1000 else 0,
    )
}

/** Ringing/connecting: the status pill reads "Chiamata in corso…", the orb is `thinking`. */
@Preview(name = "In chiamata — dark, chiamata in corso", showBackground = true, backgroundColor = 0xFF0C0D0F, widthDp = 400, heightDp = 820)
@Composable
internal fun CallScreenRingingDarkPreview() {
    BrainTheme(ThemeMode.DARK) { CallScreenPreviewContent(CallState.DIALING) }
}

/** Connected: the aqua status pill, "In chiamata · m:ss". */
@Preview(name = "In chiamata — dark, connesso (aqua)", showBackground = true, backgroundColor = 0xFF0C0D0F, widthDp = 400, heightDp = 820)
@Composable
internal fun CallScreenActiveDarkPreview() {
    BrainTheme(ThemeMode.DARK) { CallScreenPreviewContent(CallState.ACTIVE, connectedSecondsAgo = 83) }
}

@Preview(name = "In chiamata — light, connesso (aqua)", showBackground = true, backgroundColor = 0xFFF7F7F5, widthDp = 400, heightDp = 820)
@Composable
internal fun CallScreenActiveLightPreview() {
    BrainTheme(ThemeMode.LIGHT) { CallScreenPreviewContent(CallState.ACTIVE, connectedSecondsAgo = 83) }
}

/** On hold: the amber status pill, "In attesa", and the Attesa control inverted. */
@Preview(name = "In chiamata — dark, in attesa (amber)", showBackground = true, backgroundColor = 0xFF0C0D0F, widthDp = 400, heightDp = 820)
@Composable
internal fun CallScreenHoldDarkPreview() {
    BrainTheme(ThemeMode.DARK) { CallScreenPreviewContent(CallState.HOLDING, connectedSecondsAgo = 40) }
}

/** Recording: Registra is rose-tonal with its own running timer instead of the static label. */
@Preview(name = "In chiamata — dark, registra (rose)", showBackground = true, backgroundColor = 0xFF0C0D0F, widthDp = 400, heightDp = 820)
@Composable
internal fun CallScreenRecordingDarkPreview() {
    BrainTheme(ThemeMode.DARK) {
        CallScreenPreviewContent(CallState.ACTIVE, connectedSecondsAgo = 140, recording = true, recordingSinceSeconds = 7)
    }
}

/** Fold (DESIGN.md §4): orb+name+status left, card+grid+end-call right — same CallScreen, just wide. */
@Preview(name = "In chiamata — fold", showBackground = true, backgroundColor = 0xFF0C0D0F, widthDp = 900, heightDp = 820)
@Composable
internal fun CallScreenFoldPreview() {
    BrainTheme(ThemeMode.DARK) { CallScreenPreviewContent(CallState.ACTIVE, connectedSecondsAgo = 83) }
}
