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
import io.github.enricof64.eri.phone.domain.RecentCall
import io.github.enricof64.eri.phone.domain.RecentKind
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.ThemeMode

// Fake data only (DESIGN.md §4 preview, no real numbers/names — this repo is public). Same
// "+1 555 01xx" convention as every other stage of this restyle.
private val previewCalls = listOf(
    RecentCall(1, "+1 555 0100", "Lucia", RecentKind.INCOMING, 1_762_000_000_000L - 3_600_000L, 184, account = "sim1"),
    RecentCall(2, "+1 555 0142", "24/7 Officina auto", RecentKind.OUTGOING, 1_762_000_000_000L - 7_200_000L, 42),
)

@Composable
private fun RailPreviewContent(settingsOpen: Boolean = false) {
    PhoneNavRail(
        selected = Tab.RECENTS.ordinal, missed = 2, settingsOpen = settingsOpen,
        onSelect = {}, onOrbTap = {}, onOrbLongPress = {}, onTune = {},
    )
}

/** 84dp wide, orb 52dp at the top, the 4 destinations 68×60dp, `tune` at the bottom (DESIGN.md §4). */
@Preview(name = "Fold rail — dark", showBackground = true, backgroundColor = 0xFF0C0D0F, widthDp = 84, heightDp = 820)
@Composable
internal fun PhoneNavRailDarkPreview() {
    BrainTheme(ThemeMode.DARK) { RailPreviewContent() }
}

@Preview(name = "Fold rail — light", showBackground = true, backgroundColor = 0xFFF7F7F5, widthDp = 84, heightDp = 820)
@Composable
internal fun PhoneNavRailLightPreview() {
    BrainTheme(ThemeMode.LIGHT) { RailPreviewContent() }
}

/** `tune` on `s2` instead of a tab while Impostazioni is open — the rail's own way back out. */
@Preview(name = "Fold rail — settings open", showBackground = true, backgroundColor = 0xFF0C0D0F, widthDp = 84, heightDp = 820)
@Composable
internal fun PhoneNavRailSettingsPreview() {
    BrainTheme(ThemeMode.DARK) { RailPreviewContent(settingsOpen = true) }
}

/**
 * The composed Fold shell (DESIGN.md §4): rail 84dp + Recenti's list pane at its real 400dp +
 * the empty detail pane taking the rest — `PhoneApp.kt` itself needs the real container/VM so
 * it cannot be previewed directly; this assembles the same three pieces it wires together.
 */
@Preview(name = "Fold shell — rail + list(400dp) + empty detail", showBackground = true, backgroundColor = 0xFF0C0D0F, widthDp = 900, heightDp = 820)
@Composable
internal fun PhoneFoldShellPreview() {
    BrainTheme(ThemeMode.DARK) {
        Row(Modifier.fillMaxSize()) {
            PhoneNavRail(selected = Tab.RECENTS.ordinal, missed = 1, settingsOpen = false, onSelect = {}, onOrbTap = {}, onOrbLongPress = {}, onTune = {})
            Box(Modifier.width(400.dp).fillMaxHeight()) {
                RecentsScreen(previewCalls, granted = true, onGrant = {}, onCall = {}, onOpen = {}, wide = true, selectedId = null)
            }
            Box(Modifier.weight(1f).fillMaxHeight()) { ContactSchedaEmptyState() }
        }
    }
}
