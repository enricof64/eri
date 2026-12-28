// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.ui

import androidx.compose.runtime.Composable
import androidx.compose.ui.tooling.preview.Preview
import io.github.enricof64.eri.phone.domain.CallChannel
import io.github.enricof64.eri.phone.domain.ContactView
import io.github.enricof64.eri.phone.domain.LabelledValue
import io.github.enricof64.eri.phone.domain.LinkedApp
import io.github.enricof64.eri.phone.domain.PhoneContact
import io.github.enricof64.eri.phone.domain.RecentCall
import io.github.enricof64.eri.phone.domain.RecentKind
import io.github.enricof64.eri.phone.domain.SimState
import io.github.enricof64.eri.phone.domain.SimUi
import io.github.enricof64.eri.shared.model.CallerBrief
import io.github.enricof64.eri.shared.model.CallerBirthday
import io.github.enricof64.eri.shared.model.CallerCommitment
import io.github.enricof64.eri.shared.model.CallerContact
import io.github.enricof64.eri.shared.model.CallerImportant
import io.github.enricof64.eri.shared.model.CallerLastContact
import io.github.enricof64.eri.shared.model.CallerRelation
import io.github.enricof64.eri.shared.model.CallerSummary
import io.github.enricof64.eri.shared.model.CallerInfo
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.ThemeMode

// Fake data only (DESIGN.md §3/§4 preview, no real numbers/names — this repo is public).
// Invented, in the format privacy-guard itself suggests (+1 555 01xx) — never a number or
// name that looks real.
private val previewContact = PhoneContact(10, "Lucia Bianchi", listOf("+1 555 0100"), starred = true)

private val previewView = ContactView(
    contactId = 10, lookupKey = "preview", name = "Lucia Bianchi",
    phones = listOf(LabelledValue("+1 555 0100", "mobile")),
    emails = listOf(LabelledValue("lucia@example.org", "home")),
    addresses = listOf(LabelledValue("Via dell'Esempio 12, Milano", "home")),
    events = listOf(LabelledValue("--11-02", "birthday")),
    company = "Studio Esempio", jobTitle = "Architetto",
    websites = listOf("example.org"),
    groups = listOf("ICE"),
    notes = listOf("Preferisce essere chiamata dopo le 18."),
    accounts = listOf("Google · lucia@example.org", "DAVx⁵"),
    linked = listOf(LinkedApp("com.whatsapp", messageRow = 1L, voiceRow = 2L)),
    starred = true,
)

private val previewBrain = CallerInfo(
    known = true,
    contact = CallerContact(
        id = "1", name = "Lucia Bianchi (Lu)", relation = "Amica",
        brief = CallerBrief(fact = "Allergica ai gatti.", tasks = listOf("Portare il regalo di compleanno")),
        birthdayInDays = 3,
        // the person card (roadmap C6): invented people, every line from the CRM
        firstName = "Lucia", lastName = "Bianchi", nickname = "Lu",
        summary = CallerSummary(text = "Amica di famiglia, fa la pasticcera. Adora le torte al limone."),
        lastContact = CallerLastContact(date = "2026-12-20", channel = "call", text = "Parlato della festa di sabato"),
        important = CallerImportant(
            birthday = CallerBirthday(monthDay = "12-30", inDays = 3, age = 41),
            relations = listOf(CallerRelation("friend")),
            commitments = listOf(CallerCommitment("Restituire la scala", due = "2026-12-30", direction = "owed_by_me")),
            notes = listOf("Allergica ai gatti"),
        ),
    ),
)

private val previewRecents = listOf(
    RecentCall(1, "+1 555 0100", "Lucia Bianchi", RecentKind.INCOMING, 1_762_000_000_000L - 3_600_000L, 184),
    RecentCall(2, "+1 555 0100", "Lucia Bianchi", RecentKind.MISSED, 1_762_000_000_000L - 90_000_000L, 0),
)

private val previewSims = listOf(
    SimUi("sim1", "IT", 0, SimState.OK, isDefault = true),
    SimUi("sim2", "FR", 1, SimState.OK),
)

@Composable
private fun ContactSchedaPreviewContent(wide: Boolean = false) {
    ContactSchedaScreen(
        contact = previewContact, view = previewView, channel = CallChannel.CELLULAR,
        installed = setOf("com.whatsapp"), hasClone = false, brain = previewBrain, connected = true,
        recents = previewRecents, simLabel = { id -> previewSims.firstOrNull { it.id == id }?.label },
        wide = wide, onBack = if (wide) null else ({}),
        onEdit = {}, onChannel = {}, sims = previewSims, sim = null, onSim = {},
        onCall = { _, _ -> }, onVideo = {}, onAddContact = null, onPill = {},
        onLinked = { _, _ -> }, onCloneChat = {}, onEriMessaggi = {},
        onStar = {}, onShare = {}, blocked = false, onBlock = {},
        alwaysRecord = true, onAlwaysRecord = {}, onDelete = {},
    )
}

@Preview(name = "Scheda contatto — dark", showBackground = true, backgroundColor = 0xFF0C0D0F, widthDp = 400, heightDp = 1400)
@Composable
internal fun ContactSchedaDarkPreview() {
    BrainTheme(ThemeMode.DARK) { ContactSchedaPreviewContent() }
}

@Preview(name = "Scheda contatto — light", showBackground = true, backgroundColor = 0xFFF7F7F5, widthDp = 400, heightDp = 1400)
@Composable
internal fun ContactSchedaLightPreview() {
    BrainTheme(ThemeMode.LIGHT) { ContactSchedaPreviewContent() }
}

/**
 * Fold open (DESIGN.md §4): no back button, side-by-side header, the ULTIME CHIAMATE |
 * PREFERENZE grid. 430dp, not the Fold's ~900dp artboard — `PhoneApp.kt`'s real detail pane is
 * `rail 84dp + list 400dp` wide minus the device's own width (the rest, not a 50/50 split, so it
 * can clear the hinge), which a fixed preview width can only approximate; 430dp is a
 * representative narrower case, not a measured one.
 */
@Preview(name = "Scheda contatto — fold (wide, pane width)", showBackground = true, backgroundColor = 0xFF0C0D0F, widthDp = 430, heightDp = 1100)
@Composable
internal fun ContactSchedaFoldPreview() {
    BrainTheme(ThemeMode.DARK) { ContactSchedaPreviewContent(wide = true) }
}

/** Fold open, nothing selected (DESIGN.md §4 «Scheda vuota»): the 120dp interactive orb + rings. */
@Preview(name = "Scheda contatto — fold empty", showBackground = true, backgroundColor = 0xFF0C0D0F, widthDp = 420, heightDp = 820)
@Composable
internal fun ContactSchedaEmptyPreview() {
    BrainTheme(ThemeMode.DARK) { ContactSchedaEmptyState() }
}
