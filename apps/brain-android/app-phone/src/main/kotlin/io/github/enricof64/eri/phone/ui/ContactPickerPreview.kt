// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.ui

import androidx.compose.runtime.Composable
import androidx.compose.ui.tooling.preview.Preview
import io.github.enricof64.eri.phone.domain.PhoneContact
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.ThemeMode

// Fake data only (public repo): invented +1 555 01xx numbers.
private val pickerContacts = listOf(
    PhoneContact(1, "Adriano", listOf("+1 555 0101")),
    PhoneContact(2, "Alba", listOf("+1 555 0102")),
    PhoneContact(3, "Beatrice", listOf("+1 555 0103", "+1 555 0104")),
    PhoneContact(5, "Lucia", listOf("+1 555 0106")),
)

@Preview(name = "Add to existing — dark", showBackground = true, backgroundColor = 0xFF0C0D0F, widthDp = 400, heightDp = 820)
@Composable
internal fun ContactPickerDarkPreview() {
    BrainTheme(ThemeMode.DARK) { ContactPickerScreen("+1 555 0199", pickerContacts, {}, {}) }
}

@Preview(name = "Add to existing — light", showBackground = true, backgroundColor = 0xFFF7F7F5, widthDp = 400, heightDp = 820)
@Composable
internal fun ContactPickerLightPreview() {
    BrainTheme(ThemeMode.LIGHT) { ContactPickerScreen("+1 555 0199", pickerContacts, {}, {}) }
}
