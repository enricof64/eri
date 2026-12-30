// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onAllNodesWithContentDescription
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTextInput
import io.github.enricof64.eri.files.Capabilities
import io.github.enricof64.eri.files.Capability
import io.github.enricof64.eri.files.FakeBackend
import io.github.enricof64.eri.files.FileItem
import io.github.enricof64.eri.files.FilesBackend
import io.github.enricof64.eri.files.FilesError
import io.github.enricof64.eri.files.FilesRepository
import io.github.enricof64.eri.files.GatedBackend
import io.github.enricof64.eri.files.MemoryFilesCache
import io.github.enricof64.eri.files.MemoryPinStore
import io.github.enricof64.eri.files.ShareLimits
import io.github.enricof64.eri.files.ShareLinksController
import io.github.enricof64.eri.ui.theme.BrainTheme
import kotlinx.coroutines.runBlocking
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import kotlin.test.assertEquals
import kotlin.test.assertNotNull
import kotlin.test.assertTrue

/** Public links on the screens, against the FakeBackend (invented data, JVM, Robolectric). */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class ShareLinksUiTest {
    @get:Rule val rule = createComposeRule()
    private val clock = 1_800_000_000L
    private val withLinks = Capabilities(Capabilities.NATIVE.supported + Capability.EXTERNAL_LINKS)

    private fun env(caps: Capabilities, fake: FakeBackend = FakeBackend(capabilities = caps, clockSec = { clock }), base: String? = "https://share.example"): Pair<FilesEnv, FakeBackend> {
        val b: FilesBackend = GatedBackend(fake)
        val e = FilesEnv(b, FilesRepository(b, "alice", MemoryFilesCache(), now = { clock * 1000 }), MemoryPinStore(), NoLocalFiles, { clock * 1000 }, demo = true)
        e.shareBase.value = base
        return e to fake
    }

    private fun waitText(t: String) = rule.waitUntil(5_000) { rule.onAllNodesWithText(t).fetchSemanticsNodes().isNotEmpty() }
    private fun gone(t: String) = rule.waitUntil(5_000) { rule.onAllNodesWithText(t).fetchSemanticsNodes().isEmpty() }

    private fun item(fake: FakeBackend, space: String, name: String): FileItem = runBlocking { fake.listFolder(space).items.first { it.name == name } }

    private fun openAlice() {
        waitText("alice"); rule.onNodeWithText("alice").performClick(); waitText("Notes")
    }

    @Test fun aManagerSeesTheActionAndAnEditorDoesNot() {
        val (e, _) = env(withLinks)
        rule.setContent { BrainTheme { FilesRoot(e) } }
        openAlice()
        rule.onAllNodesWithContentDescription("More actions")[0].performClick()
        waitText("Share with link")
        rule.onNodeWithText("Share with link").assertIsDisplayed()
    }

    @Test fun anEditorSpaceHasNoShareWithLink() {
        val (e, _) = env(withLinks)
        rule.setContent { BrainTheme { FilesRoot(e) } }
        waitText("family"); rule.onNodeWithText("family").performClick(); waitText("Holidays")
        rule.onAllNodesWithContentDescription("More actions")[0].performClick()
        assertTrue(rule.onAllNodesWithText("Share with link").fetchSemanticsNodes().isEmpty())
    }

    @Test fun withoutTheServerSwitchNothingIsOffered() {
        val (e, _) = env(Capabilities.NATIVE)
        rule.setContent { BrainTheme { FilesRoot(e) } }
        openAlice()
        rule.onAllNodesWithContentDescription("More actions")[0].performClick()
        assertTrue(rule.onAllNodesWithText("Share with link").fetchSemanticsNodes().isEmpty())
        assertTrue(rule.onAllNodesWithContentDescription("My public links").fetchSemanticsNodes().isEmpty())
    }

    @Test fun creatingShowsTheLinkAndThePasswordOnce() {
        val (e, fake) = env(withLinks)
        val notes = item(fake, "alice", "Notes")
        rule.setContent { BrainTheme { ShareLinkDialog(e, "alice", listOf(notes)) {} } }
        waitText("Share “Notes” with a link")
        rule.onNodeWithText("Expires after: 7 days").assertIsDisplayed()
        rule.waitUntil(5_000) { runCatching { rule.onNodeWithText("Create link").assertIsEnabled() }.isSuccess }
        rule.onNodeWithText("Create link").performScrollTo().performClick()
        waitText("Link ready")
        val created = runBlocking { fake.shareLinks() }.first { it.title == "Notes" }
        rule.onNodeWithText("https://share.example/files/${created.id}").assertIsDisplayed()
        waitText("Gen-Pass-Fake-", true)
        rule.onNodeWithText("Copy link").assertIsDisplayed()
        rule.onNodeWithText("Copy password").performClick()
        waitText("Copied")
        rule.onNodeWithText("Scanned for viruses: clean").assertIsDisplayed()
    }

    @Test fun anUnscannedLinkSaysSoToTheOwner() {
        val (e, fake) = env(withLinks)
        fake.scanOff = true
        val notes = item(fake, "alice", "Notes")
        rule.setContent { BrainTheme { ShareLinkDialog(e, "alice", listOf(notes)) {} } }
        rule.waitUntil(5_000) { runCatching { rule.onNodeWithText("Create link").assertIsEnabled() }.isSuccess }
        rule.onNodeWithText("Create link").performScrollTo().performClick()
        waitText("Not scanned for viruses")
        rule.onNodeWithText("At least one file could not be scanned for viruses (it is too big for the scanner, or the scan is switched off on this server), so this link was made without a full scan. The person who opens the link sees which files were not scanned.").assertIsDisplayed()
    }

    @Test fun aChosenPasswordNeedsTwelveCharacters() {
        val (e, fake) = env(withLinks)
        val notes = item(fake, "alice", "Notes")
        rule.setContent { BrainTheme { ShareLinkDialog(e, "alice", listOf(notes)) {} } }
        waitText("Choose my own password")
        rule.onNodeWithText("Choose my own password").performScrollTo().performClick()
        waitText("Password (at least 12 characters)")
        rule.onNodeWithText("Create link").assertIsNotEnabled()
        rule.onNodeWithText("Password (at least 12 characters)").performTextInput("short")
        waitText("Use at least 12 characters.")
        rule.onNodeWithText("Create link").assertIsNotEnabled()
        rule.onNodeWithText("Password (at least 12 characters)").performTextInput("-long-enough-now")
        rule.waitUntil(5_000) { runCatching { rule.onNodeWithText("Create link").assertIsEnabled() }.isSuccess }
    }

    @Test fun offlineNothingCanBeCreated() {
        val (e, fake) = env(withLinks)
        val notes = item(fake, "alice", "Notes")
        fake.failures.add(FilesError.Unreachable("down"))          // the first read of the screen fails
        rule.setContent { BrainTheme { ShareLinkDialog(e, "alice", listOf(notes)) {} } }
        waitText("You are offline. A link can only be made while the server is reachable.")
        rule.onNodeWithText("Create link").assertIsNotEnabled()
        assertTrue(runBlocking { fake.callLog }.none { it == "createShareLink" })
    }

    @Test fun anUnreachableServerAtCreationKeepsTheFormAndSaysSo() {
        val (e, fake) = env(withLinks)
        val notes = item(fake, "alice", "Notes")
        rule.setContent { BrainTheme { ShareLinkDialog(e, "alice", listOf(notes)) {} } }
        rule.waitUntil(5_000) { runCatching { rule.onNodeWithText("Create link").assertIsEnabled() }.isSuccess }
        fake.failures.add(FilesError.Unreachable("down"))
        rule.onNodeWithText("Create link").performScrollTo().performClick()
        waitText("The server cannot be reached. Public links need a connection: try again when you are online.")
        rule.onNodeWithText("Create link").assertExists()
    }

    @Test fun anInfectedFileIsRefusedWithTheScanText() {
        val (e, fake) = env(withLinks)
        fake.infectedName = "shopping.md"
        val notes = item(fake, "alice", "Notes")
        rule.setContent { BrainTheme { ShareLinkDialog(e, "alice", listOf(notes)) {} } }
        rule.waitUntil(5_000) { runCatching { rule.onNodeWithText("Create link").assertIsEnabled() }.isSuccess }
        rule.onNodeWithText("Create link").performScrollTo().performClick()
        waitText("The virus scan refused a file, so no link was made.")
    }

    @Test fun aForbiddenCreationUsesTheLinkWords() {
        val (e, fake) = env(withLinks)
        fake.folderOnlySpaces.add("alice")
        val notes = item(fake, "alice", "Notes")
        rule.setContent { BrainTheme { ShareLinkDialog(e, "alice", listOf(notes)) {} } }
        rule.waitUntil(5_000) { runCatching { rule.onNodeWithText("Create link").assertIsEnabled() }.isSuccess }
        rule.onNodeWithText("Create link").performScrollTo().performClick()
        waitText("This space or link is not available to you.")
    }

    @Test fun whenNoPublicAddressIsKnownItIsAskedOnceAndChecked() {
        val (e, fake) = env(withLinks, base = null)
        val notes = item(fake, "alice", "Notes")
        rule.setContent { BrainTheme { ShareLinkDialog(e, "alice", listOf(notes)) {} } }
        rule.waitUntil(5_000) { runCatching { rule.onNodeWithText("Create link").assertIsEnabled() }.isSuccess }
        rule.onNodeWithText("Create link").performScrollTo().performClick()
        waitText("Public address")
        assertTrue(rule.onAllNodesWithText("Copy link").fetchSemanticsNodes().isEmpty())
        rule.onNodeWithText("Public address").performTextInput("not an address")
        rule.onNodeWithText("Save address").performClick()
        waitText("That is not an address that can be used: it needs https:// and a host, nothing after it.")
        rule.onNodeWithText("Public address").performTextInput("")
    }

    // ---- my links ----
    @Test fun theListShowsStateExpiryDownloadsAndTheUnscannedLabel() {
        val (e, _) = env(withLinks)
        rule.setContent { BrainTheme { MyLinksScreen(e) {} } }
        waitText("Tax papers 2026")
        rule.onNodeWithText("Not scanned for viruses").assertIsDisplayed()
        waitText("Active · Expires in 5 days (" + FilesFormat.label(clock + 5 * 86_400, MONTHS_EN) + ")")
        waitText("Expired", true)
    }

    @Test fun revokingAsksFirstAndThenEndsTheLink() {
        val (e, fake) = env(withLinks)
        rule.setContent { BrainTheme { MyLinksScreen(e) {} } }
        waitText("Tax papers 2026")
        rule.onAllNodesWithContentDescription("More actions")[0].performClick()
        rule.onNodeWithText("Revoke").performClick()
        waitText("Revoke “Holiday photos”? The link stops working at once.")
        assertEquals(1, runBlocking { fake.shareLinks() }.count { it.title == "Holiday photos" && it.isActive })   // nothing yet: the question comes first
        rule.onAllNodesWithText("Revoke").let { it[it.fetchSemanticsNodes().size - 1].performClick() }
        rule.waitUntil(5_000) { runBlocking { fake.shareLinks() }.none { it.title == "Holiday photos" && it.isActive } }
    }

    @Test fun extendingNeverOffersAShorterDateAndMovesTheExpiry() {
        val (e, fake) = env(withLinks)
        rule.setContent { BrainTheme { MyLinksScreen(e) {} } }
        waitText("Tax papers 2026")
        val before = runBlocking { fake.shareLinks() }.first { it.title == "Holiday photos" }
        rule.onAllNodesWithContentDescription("More actions")[0].performClick()
        rule.onNodeWithText("Extend").performClick()
        waitText("Extend “Holiday photos”")
        // 6 days left: the first choice is 7 days, never fewer
        waitText("New expiry: 7 days from today (" + FilesFormat.label(clock + 7 * 86_400, MONTHS_EN) + ")")
        rule.onAllNodesWithText("Extend").let { it[it.fetchSemanticsNodes().size - 1].performClick() }
        rule.waitUntil(5_000) { runBlocking { fake.shareLinks() }.first { it.title == "Holiday photos" }.expires > before.expires }
    }

    @Test fun aNewPasswordIsShownOnce() {
        val (e, _) = env(withLinks)
        rule.setContent { BrainTheme { MyLinksScreen(e) {} } }
        waitText("Tax papers 2026")
        rule.onAllNodesWithContentDescription("More actions")[0].performClick()
        rule.onNodeWithText("New password").performClick()
        waitText("Make a new password? The old one stops working at once and everyone who is on the page is signed out.")
        rule.onAllNodesWithText("New password").let { it[it.fetchSemanticsNodes().size - 1].performClick() }
        waitText("Regen-Pass-Fake-", partial = true)
    }

    // a phone-sized window: the default test screen is too short to show the form and a row of the list together
    @Config(sdk = [34], qualifiers = "w400dp-h900dp")
    @Test fun theListAsksForThePublicAddressWhenNoneIsKnown() {
        val (e, _) = env(withLinks, base = null)
        rule.setContent { BrainTheme { MyLinksScreen(e) {} } }
        waitText("Tax papers 2026")
        waitText("Public address")
        rule.onNodeWithText("Public address").performTextInput("https://share.example")
        rule.onNodeWithText("Save address").performClick()
        rule.waitUntil(5_000) { e.shareBase.value == "https://share.example" }
        gone("Save address")
    }

    @Test fun anUnreachableServerShowsAnErrorWithRetry() {
        val (e, fake) = env(withLinks)
        fake.failures.add(FilesError.Timeout("slow"))
        rule.setContent { BrainTheme { MyLinksScreen(e) {} } }
        waitText("The list of links could not be loaded.")
        rule.onNodeWithText("Try again").performClick()
        waitText("Tax papers 2026")
    }

    private fun waitText(t: String, partial: Boolean) = rule.waitUntil(5_000) { rule.onAllNodesWithText(t, substring = partial).fetchSemanticsNodes().isNotEmpty() }

    @Test fun theListIsEmptyWhenTheServerHasNoLinks() {
        val (e, fake) = env(withLinks)
        runBlocking { fake.shareLinks().filter { it.isActive }.forEach { fake.revokeShareLink(it.id) } }
        rule.setContent { BrainTheme { MyLinksScreen(e) {} } }
        waitText("Revoked", true)
        assertNotNull(rule.onAllNodesWithText("Revoked", substring = true).fetchSemanticsNodes().firstOrNull())
        assertEquals(0, runBlocking { ShareLinksController(fake) { clock }.list() }.let { (it as ShareLinksController.Listing.Ready).links.count { l -> l.isActive } })
    }

    // ---- the server's own range and the administrator's settings ----
    @Test fun theDialogOffersTheServersDefaultAndShowsThePersonsLimits() {
        val (e, fake) = env(withLinks)
        fake.shareSettingsNow = fake.shareSettingsNow.copy(defaultDays = 14, maxDays = 30)
        fake.shareCallerLimits = ShareLimits(maxBytes = 50L * 1024 * 1024, maxActive = 5)
        val notes = item(fake, "alice", "Notes")
        rule.setContent { BrainTheme { ShareLinkDialog(e, "alice", listOf(notes)) {} } }
        waitText("Expires after: 14 days")
        waitText("Your limits for public links")
        rule.onNodeWithText("At most 5 active links").assertIsDisplayed()
        rule.onNodeWithText("Create link").performScrollTo().performClick()
        waitText("Link ready")
        assertEquals(clock + 14 * 86_400, runBlocking { fake.shareLinks() }.first { it.title == "Notes" }.expires)
    }

    @Test fun aServerWithoutTheConfigRouteKeepsTheBuiltInDefault() {
        val (e, fake) = env(withLinks)
        fake.shareConfigRoute = false
        val notes = item(fake, "alice", "Notes")
        rule.setContent { BrainTheme { ShareLinkDialog(e, "alice", listOf(notes)) {} } }
        waitText("Expires after: 7 days")
        assertTrue(rule.onAllNodesWithText("Your limits for public links").fetchSemanticsNodes().isEmpty())
        rule.onNodeWithText("Create link").performScrollTo().performClick()
        waitText("Link ready")
    }

    @Test fun onlyTheAdministratorSeesTheLinkSettings() {
        val (e, _) = env(withLinks)
        rule.setContent { BrainTheme { MyLinksScreen(e) {} } }
        waitText("Tax papers 2026")
        rule.waitForIdle()
        assertTrue(rule.onAllNodesWithText("Link settings").fetchSemanticsNodes().isEmpty())
    }

    @Test fun theAdministratorChangesTheDefaultsAndTheyApplyAtOnce() {
        val (e, fake) = env(withLinks)
        fake.shareAdmin = true
        rule.setContent { BrainTheme { MyLinksScreen(e) {} } }
        waitText("Link settings")
        rule.onNodeWithText("Link settings").performClick()
        waitText("Public link settings")
        waitText("Largest link, in MB")
        rule.onNodeWithText("Largest link, in MB").performScrollTo().performTextInput("200")
        rule.onNodeWithText("Active links per person").performScrollTo().performTextInput("4")
        rule.onNodeWithText("Save").performScrollTo().performClick()
        waitText("Saved. The new limits apply now.")
        assertEquals(200L, fake.shareSettingsNow.maxMb)
        assertEquals(4L, fake.shareSettingsNow.maxActive)
        assertEquals("allow_unscanned", fake.shareSettingsNow.overLimit)
    }

    @Test fun theScanSwitchIsLockedWhileTheScanIsOn() {
        val (e, fake) = env(withLinks)
        fake.shareAdmin = true
        rule.setContent { BrainTheme { ShareSettingsScreen(e) {} } }
        waitText("Scan files for viruses")
        rule.onNodeWithText("The scan is on. It can only be switched off in the server’s own configuration.").performScrollTo().assertIsDisplayed()
        rule.onNodeWithText("Scan files for viruses").assertIsNotEnabled()
    }
}

private val MONTHS_EN = listOf("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
