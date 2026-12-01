// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.ui

import androidx.compose.runtime.Composable
import androidx.compose.ui.tooling.preview.Preview
import io.github.enricof64.eri.phone.domain.RecentCall
import io.github.enricof64.eri.phone.domain.RecentKind
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.ThemeMode

// Fake data only (DESIGN.md §3 preview, no real numbers/names — this repo is public).
// `now` is fixed so TODAY/YESTERDAY/this-week/older all show up deterministically.
private const val NOW = 1_762_000_000_000L // 2026-11-01T13:46:40Z, a Sunday
private fun h(n: Long) = n * 3_600_000L
private fun d(n: Long) = n * 86_400_000L

// Invented data only, in the format privacy-guard itself suggests (+1 555 0100,
// +33 6 39 98 xx xx) — never a number or name that looks real.
private val previewCalls = listOf(
    RecentCall(1, "+1 555 0100", "Lucia", RecentKind.INCOMING, NOW - h(1), 184, account = "sim1"),
    RecentCall(2, "+1 555 0100", "Lucia", RecentKind.INCOMING, NOW - h(2), 95, account = "sim1"),
    RecentCall(3, "+1 555 0142", "24/7 Officina auto", RecentKind.OUTGOING, NOW - h(3), 42),
    RecentCall(4, "+33 6 39 98 xx xx", null, RecentKind.MISSED, NOW - h(5), 0),
    RecentCall(5, "+1 555 0199", null, RecentKind.MISSED, NOW - h(6), 0),
    RecentCall(6, "+1 555 0171", "Luca ufficio", RecentKind.OUTGOING, NOW - d(1) - h(1), 611, account = "sim2"),
    RecentCall(7, "+1 555 0133", "Matteo", RecentKind.REJECTED, NOW - d(3), 0),
    RecentCall(8, "+1 555 0155", "Studio Rossi", RecentKind.INCOMING, NOW - d(5), 218),
    RecentCall(9, "+1 555 0188", "Banca Esempio", RecentKind.OUTGOING, NOW - d(20), 76),
)

/** Lookup verdicts (DESIGN.md §3 "unknown numbers"), wired for the two nameless rows above. */
private fun previewVerdict(number: String): String? = when (number) {
    "+1 555 0199" -> "spam"
    else -> null
}

@Composable
private fun RecentsPreviewContent() {
    RecentsScreen(
        calls = previewCalls, granted = true, onGrant = {}, onCall = {}, onOpen = {},
        verdictOf = ::previewVerdict,
        simLabel = { id -> when (id) { "sim1" -> "SIM 1"; "sim2" -> "SIM 2"; else -> null } },
        now = NOW,
    )
}

@Preview(name = "Recenti — dark", showBackground = true, backgroundColor = 0xFF0C0D0F, widthDp = 400, heightDp = 820)
@Composable
internal fun RecentsDarkPreview() {
    BrainTheme(ThemeMode.DARK) { RecentsPreviewContent() }
}

@Preview(name = "Recenti — light", showBackground = true, backgroundColor = 0xFFF7F7F5, widthDp = 400, heightDp = 820)
@Composable
internal fun RecentsLightPreview() {
    BrainTheme(ThemeMode.LIGHT) { RecentsPreviewContent() }
}

/**
 * Fold open (DESIGN.md §4): same rows, the list pane only, at its real 400dp width (stage 9
 * fixed the split from 50/50 to rail 84dp + list 400dp + detail the rest) — the detail pane
 * (stage 4) is its own preview, `ContactSchedaPreview.kt`.
 */
@Preview(name = "Recenti — fold (list pane, 400dp)", showBackground = true, backgroundColor = 0xFF0C0D0F, widthDp = 400, heightDp = 820)
@Composable
internal fun RecentsFoldPreview() {
    BrainTheme(ThemeMode.DARK) {
        RecentsScreen(
            calls = previewCalls, granted = true, onGrant = {}, onCall = {}, onOpen = {},
            verdictOf = ::previewVerdict,
            simLabel = { id -> when (id) { "sim1" -> "SIM 1"; "sim2" -> "SIM 2"; else -> null } },
            now = NOW, wide = true, selectedId = 1L,
        )
    }
}
