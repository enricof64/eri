// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.ui

import androidx.compose.runtime.Composable
import androidx.compose.ui.tooling.preview.Preview
import io.github.enricof64.eri.phone.domain.CallChannel
import io.github.enricof64.eri.phone.domain.PhoneContact
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.ThemeMode

// Fake data only (DESIGN.md §3 preview, no real numbers/names — this repo is public). Same
// "+1 555 01xx" / fictional-name convention as stages 2-5. Five favourites so the phone grid's
// trailing Aggiungi tile lands mid-row (2 rows of 3 + the tile), and one WhatsApp contact to
// exercise the mono channel label's non-cellular branch.
private val previewFavourites = listOf(
    PhoneContact(1, "Adriano Conti", listOf("+1 555 0101"), starred = true),
    PhoneContact(2, "Beatrice", listOf("+1 555 0102"), starred = true),
    PhoneContact(3, "Carlo", listOf("+1 555 0103"), starred = true),
    PhoneContact(4, "Delia Marino", listOf("+1 555 0104"), starred = true),
    PhoneContact(5, "Elio", listOf("+1 555 0105"), starred = true),
)

private fun previewChannel(ct: PhoneContact): CallChannel =
    if (ct.id == 2L) CallChannel.WHATSAPP else CallChannel.CELLULAR

@Composable
private fun FavouritesGridPreviewContent() {
    FavouritesScreen(
        contacts = previewFavourites, granted = true, onGrant = {},
        channelOf = ::previewChannel, onCall = {}, onOpen = {}, onAdd = {},
        assistantName = "Nova", onAssistant = {},
    )
}

@Composable
private fun FavouritesListPreviewContent(selectedId: Long? = null) {
    FavouritesListScreen(
        contacts = previewFavourites, granted = true, onGrant = {},
        channelOf = ::previewChannel, onOpen = {},
        wide = true, selectedId = selectedId, assistantName = "Nova", onAssistant = {},
    )
}

@Preview(name = "Preferiti — dark", showBackground = true, backgroundColor = 0xFF0C0D0F, widthDp = 400, heightDp = 820)
@Composable
internal fun FavouritesDarkPreview() {
    BrainTheme(ThemeMode.DARK) { FavouritesGridPreviewContent() }
}

@Preview(name = "Preferiti — light", showBackground = true, backgroundColor = 0xFFF7F7F5, widthDp = 400, heightDp = 820)
@Composable
internal fun FavouritesLightPreview() {
    BrainTheme(ThemeMode.LIGHT) { FavouritesGridPreviewContent() }
}

/** Nothing starred and no address-book permission: the pinned assistant row is still there (fallback name «ERI»). */
@Preview(name = "Preferiti — assistant only (default name)", showBackground = true, backgroundColor = 0xFF0C0D0F, widthDp = 400, heightDp = 400)
@Composable
internal fun FavouritesAssistantOnlyPreview() {
    BrainTheme(ThemeMode.DARK) {
        FavouritesScreen(contacts = emptyList(), granted = false, onGrant = {}, channelOf = ::previewChannel, onCall = {}, onOpen = {}, onAdd = {})
    }
}

/**
 * Fold open (DESIGN.md §4): "Preferiti: shows only favourites" — the list pane only, at its
 * real 400dp width (a tap selects, s2, same as Contatti/Recenti); the detail pane is
 * `ContactSchedaPreview.kt`'s own preview. Deliberately NOT the 3-column grid above — that is
 * phone-only.
 */
@Preview(name = "Preferiti — fold (list pane, 400dp)", showBackground = true, backgroundColor = 0xFF0C0D0F, widthDp = 400, heightDp = 820)
@Composable
internal fun FavouritesFoldPreview() {
    BrainTheme(ThemeMode.DARK) { FavouritesListPreviewContent(selectedId = 2L) }
}
