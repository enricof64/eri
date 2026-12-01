// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.ui

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.width
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.phone.domain.CallChannel
import io.github.enricof64.eri.phone.domain.PhoneContact
import io.github.enricof64.eri.phone.domain.SimState
import io.github.enricof64.eri.phone.domain.SimUi
import io.github.enricof64.eri.phone.domain.T9Hit
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.ThemeMode

// Fake data only (DESIGN.md §3/§4 preview, no real numbers/names — this repo is public).
// Invented, in the format privacy-guard itself suggests (+1 555 01xx) — never a number or
// name that looks real.
private val previewContact = PhoneContact(10, "Lucia Bianchi", listOf("+1 555 0100"))
private val previewHit = T9Hit(previewContact, score = 1000, nameRange = 0..4)
private val previewSims = listOf(
    SimUi("sim1", "FR", 1, SimState.OK, isDefault = true),
    SimUi("sim2", "IT", 0, SimState.OK),
)

@Composable
private fun KeypadPreviewContent(number: String, hits: List<T9Hit>, compact: Boolean = false) {
    KeypadScreen(
        number = number, onNumber = {}, hits = hits,
        channelOfHit = { CallChannel.CELLULAR },
        onCall = { _, _, _ -> }, onOpenHit = {},
        brainLine = null, hasWhatsApp = false,
        sims = previewSims, sim = null, onSim = {},
        onAddContact = {}, onOrbLongPress = {},
        compact = compact,
    )
}

/** Nothing typed yet: the DialPill shows the active/default outgoing SIM ("FR · auto"). */
@Preview(name = "Tastiera — dark, SIM pill", showBackground = true, backgroundColor = 0xFF0C0D0F, widthDp = 400, heightDp = 820)
@Composable
internal fun KeypadEmptyDarkPreview() {
    BrainTheme(ThemeMode.DARK) { KeypadPreviewContent(number = "", hits = emptyList()) }
}

/** A T9 match: the pill becomes the contact (colour dot + name + number), 36sp paired digits. */
@Preview(name = "Tastiera — dark, matched contact", showBackground = true, backgroundColor = 0xFF0C0D0F, widthDp = 400, heightDp = 820)
@Composable
internal fun KeypadMatchDarkPreview() {
    BrainTheme(ThemeMode.DARK) { KeypadPreviewContent(number = "15550100", hits = listOf(previewHit)) }
}

@Preview(name = "Tastiera — light, matched contact", showBackground = true, backgroundColor = 0xFFF7F7F5, widthDp = 400, heightDp = 820)
@Composable
internal fun KeypadMatchLightPreview() {
    BrainTheme(ThemeMode.LIGHT) { KeypadPreviewContent(number = "15550100", hits = listOf(previewHit)) }
}

/**
 * Fold open (DESIGN.md §4): the dialpad is the list pane, 68dp keys, at its real 400dp width
 * (stage 9 fixed the split from 50/50 to list 400dp + detail the rest), and the matched
 * contact's own Scheda sits in the right pane (reusing stage 4's `scheda(...)`/
 * `ContactSchedaEmptyState` two-pane `Row`, wired in `PhoneApp.kt` — not re-previewed here,
 * PhoneNavRail is its own preview, `PhoneNavRailPreview.kt`).
 */
@Preview(name = "Tastiera — fold (list 400dp, compact keys)", showBackground = true, backgroundColor = 0xFF0C0D0F, widthDp = 900, heightDp = 820)
@Composable
internal fun KeypadFoldPreview() {
    BrainTheme(ThemeMode.DARK) {
        Row(Modifier.fillMaxSize()) {
            Box(Modifier.width(400.dp).fillMaxHeight()) {
                KeypadPreviewContent(number = "15550100", hits = listOf(previewHit), compact = true)
            }
            Box(Modifier.weight(1f)) { ContactSchedaEmptyState() }
        }
    }
}
