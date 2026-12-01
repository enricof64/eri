// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.ui

import androidx.compose.runtime.Composable
import androidx.compose.ui.tooling.preview.Preview
import io.github.enricof64.eri.phone.domain.AutoRecordMode
import io.github.enricof64.eri.phone.domain.RecorderAvailability
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.ThemeMode

// Fake data only (DESIGN.md §3 preview, no real numbers/names — this repo is public).

@Composable
private fun ImpostazioniPreviewContent(isDefault: Boolean = false, recordingOn: Boolean = true) {
    ImpostazioniScreen(
        connected = true, isDefault = isDefault, roleAvailable = true,
        notificationsOff = false, phoneStateMissing = false, fsiMissing = isDefault,
        spamOn = true, replies = emptyList(),
        defaultReplies = listOf("Non posso parlare ora, ti richiamo.", "Ti chiamo più tardi.", "Sto guidando, ti richiamo appena posso."),
        recorder = if (recordingOn) RecorderAvailability.READY else RecorderAvailability.OFF,
        recordingOn = recordingOn, wifiAutoSwitch = true, meterOn = true, meterNeedsShizuku = false,
        voipOn = true, voipMap = mapOf("com.whatsapp" to "ask"), autoRecordMode = AutoRecordMode.UNKNOWN,
        debug = false, simDiag = null,
        onConnect = {}, onPreviewInCall = {}, onPermissions = {},
        onGrantNotifications = {}, onGrantPhoneState = {}, onGrantFsi = {},
        onMakeDefault = {}, onBackToSamsung = {}, onManageBlocked = {},
        onSaveReplies = {}, onSpamChange = {}, onRecordingChange = {},
        onAllowShizukuRecording = {}, onOpenShizuku = {}, onWifiAutoChange = {},
        onMeterChange = {}, onVoipChange = {}, onVoipAppPref = { _, _ -> },
        onAutoRecordMode = {}, onRunSimDiag = {}, onOpenSimulator = {},
    )
}

@Preview(name = "Impostazioni — dark", showBackground = true, backgroundColor = 0xFF0C0D0F, widthDp = 400, heightDp = 1600)
@Composable
internal fun ImpostazioniDarkPreview() {
    BrainTheme(ThemeMode.DARK) { ImpostazioniPreviewContent(isDefault = true) }
}

@Preview(name = "Impostazioni — light", showBackground = true, backgroundColor = 0xFFF7F7F5, widthDp = 400, heightDp = 1600)
@Composable
internal fun ImpostazioniLightPreview() {
    BrainTheme(ThemeMode.LIGHT) { ImpostazioniPreviewContent(isDefault = true) }
}

/**
 * Fold open (DESIGN.md §4): no two-pane split for a flat settings list — just the same
 * single column, capped at 600dp and centred (`ImpostazioniScreen`'s own `widthIn`), at the
 * Fold's full open width rather than a half-pane.
 */
@Preview(name = "Impostazioni — fold (open width)", showBackground = true, backgroundColor = 0xFF0C0D0F, widthDp = 900, heightDp = 1400)
@Composable
internal fun ImpostazioniFoldPreview() {
    BrainTheme(ThemeMode.DARK) { ImpostazioniPreviewContent(isDefault = false, recordingOn = false) }
}
