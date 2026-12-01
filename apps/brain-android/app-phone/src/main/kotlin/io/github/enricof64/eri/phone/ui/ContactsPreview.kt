// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.ui

import androidx.compose.runtime.Composable
import androidx.compose.ui.tooling.preview.Preview
import io.github.enricof64.eri.phone.domain.CallChannel
import io.github.enricof64.eri.phone.domain.PhoneContact
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.ThemeMode

// Fake data only (DESIGN.md §3 preview, no real numbers/names — this repo is public).
// Invented data only, in the format privacy-guard itself suggests (+1 555 01xx) — never a
// number or name that looks real. Spans several letters, a digit-led business name (the
// "24/7" case for `initials`), and a duplicate first letter to exercise one card per letter.
private val previewContacts = listOf(
    PhoneContact(1, "Adriano", listOf("+1 555 0101")),
    PhoneContact(2, "Alba", listOf("+1 555 0102")),
    PhoneContact(3, "Beatrice", listOf("+1 555 0103", "+1 555 0104")),
    PhoneContact(4, "24/7 Artisan", listOf("+1 555 0105")),
    PhoneContact(5, "Lucia", listOf("+1 555 0106")),
    PhoneContact(6, "Matteo ufficio", listOf("+33 6 55 01 xx xx")),
)

private fun previewChannel(ct: PhoneContact): CallChannel =
    if (ct.id == 3L) CallChannel.WHATSAPP else CallChannel.CELLULAR

@Composable
private fun ContactsPreviewContent(wide: Boolean = false, selectedId: Long? = null) {
    ContactsScreen(
        contacts = previewContacts, granted = true, onGrant = {},
        channelOf = ::previewChannel, onOpen = {},
        wide = wide, selectedId = selectedId,
    )
}

@Preview(name = "Contatti — dark", showBackground = true, backgroundColor = 0xFF0C0D0F, widthDp = 400, heightDp = 820)
@Composable
internal fun ContactsDarkPreview() {
    BrainTheme(ThemeMode.DARK) { ContactsPreviewContent() }
}

@Preview(name = "Contatti — light", showBackground = true, backgroundColor = 0xFFF7F7F5, widthDp = 400, heightDp = 820)
@Composable
internal fun ContactsLightPreview() {
    BrainTheme(ThemeMode.LIGHT) { ContactsPreviewContent() }
}

/**
 * Fold open (DESIGN.md §4): same rows, the list pane only, at its real 400dp width — a tap
 * selects (s2) instead of navigating away; the detail pane (stage 4) is its own preview,
 * `ContactSchedaPreview.kt`.
 */
@Preview(name = "Contatti — fold (list pane, 400dp)", showBackground = true, backgroundColor = 0xFF0C0D0F, widthDp = 400, heightDp = 820)
@Composable
internal fun ContactsFoldPreview() {
    BrainTheme(ThemeMode.DARK) { ContactsPreviewContent(wide = true, selectedId = 3L) }
}
