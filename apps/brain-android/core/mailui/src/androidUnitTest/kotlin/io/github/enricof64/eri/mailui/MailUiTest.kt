// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.performTextInput
import androidx.compose.ui.test.onAllNodesWithContentDescription
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.test.printToString
import androidx.compose.ui.test.performClick
import io.github.enricof64.eri.mail.CacheSize
import io.github.enricof64.eri.mail.MailOp
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage
import io.github.enricof64.eri.shared.profile.InMemorySecretStorage
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** The screens over the demo session (FakeMailBackend, invented data) on the JVM through Robolectric: list, filters, conversation, actions, search, settings, lock. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], qualifiers = "w411dp-h891dp")
class MailUiTest {
    @get:Rule val rule = createComposeRule()
    private val now = 1_798_000_000_000L
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)

    private fun env(lock: AppLockController = AppLockController.off()) = MailAppEnv(
        BrainRepository(PersistentProfileStore(InMemoryKeyValueStorage(), InMemorySecretStorage()), brainHttpClient(MockEngine { respond("{}") })),
        cacheFor = { io.github.enricof64.eri.mail.MemoryMailCache() }, nowMs = { now }, appLock = lock,
    )

    private fun show(session: MailSession = MailSession.demo(scope, { now }), lock: AppLockController = AppLockController.off()): MailSession {
        rule.setContent { BrainTheme { MailRoot(env(lock), session, onLeave = {}) } }
        return session
    }

    private fun wait(what: String, cond: () -> Boolean) = try { rule.waitUntil(5_000, cond) } catch (e: androidx.compose.ui.test.ComposeTimeoutException) {
        throw AssertionError("waiting for $what; on screen: " + rule.onRoot().printToString(60).lines().filter { it.contains("Text =") || it.contains("Selected") }.joinToString("\n"), e)
    }
    private fun waitText(t: String) = wait("text $t") { rule.onAllNodesWithText(t, substring = true).fetchSemanticsNodes().isNotEmpty() }
    private fun waitGone(t: String) = wait("gone $t") { rule.onAllNodesWithText(t, substring = true).fetchSemanticsNodes().isEmpty() }

    @Test fun theInboxMergesTheMailboxesAndSaysItIsADemo() {
        show()
        waitText("Dinner on Friday?")
        rule.onNodeWithText("Demo: invented mail. Nothing here is real and nothing leaves this phone.").assertIsDisplayed()
        rule.onNodeWithText("Quarterly report draft").assertIsDisplayed()
        rule.onNodeWithText("Reunion photos").assertIsDisplayed()          // a third mailbox, read-only
        rule.onNodeWithText("All accounts").assertIsDisplayed()
    }

    @Test fun openingAConversationShowsItsTextAndReadsIt() {
        val s = show()
        waitText("Dinner on Friday?")
        rule.onNodeWithText("Dinner on Friday?").performClick()
        waitText("are we still on for Friday at eight")
        rule.onNodeWithContentDescription("Archive").assertIsDisplayed()
        rule.waitUntil(5_000) { s.controller.inbox.value.items.none { it.cid == "c01" && it.isUnread } }
    }

    @Test fun archivingFromTheConversationLeavesTheListAndTheSnackbarUndoesIt() {
        val backend = io.github.enricof64.eri.mail.FakeMailBackend({ now })
        val repo = io.github.enricof64.eri.mail.MailRepository(backend, io.github.enricof64.eri.mail.MemoryMailCache(), { now })
        val c = io.github.enricof64.eri.mail.MailController(repo, scope) { now }
        show(MailSession(c, repo, demo = true))
        waitText("Dinner on Friday?")
        rule.onNodeWithText("Dinner on Friday?").performClick()
        waitText("are we still on for Friday at eight")
        rule.onNodeWithContentDescription("Archive").performClick()
        waitText("Archived")
        waitGone("Dinner on Friday?")
        rule.onNodeWithText("Undo").performClick()
        try { waitText("Dinner on Friday?") } catch (e: AssertionError) {
            throw AssertionError("state: items=" + c.inbox.value.items.map { it.cid } + " pending=" + repo.pendingCount() + " fail=" + repo.failures() + " server=" + backend.convs.first { it.cid == "c01" }.labels + " cache=" + repo.cache.conversation("home", "c01")?.labels + " log=" + backend.actionLog.map { it.second.map { o -> o.op } }, e)
        }
        assertTrue(c.inbox.value.items.any { it.cid == "c01" })
    }

    @Test fun aReadOnlyMailboxOffersNoStarAndExplainsInTheConversation() {
        show()
        waitText("Reunion photos")
        rule.onNodeWithText("Reunion photos").performClick()
        waitText("ERI cannot change this mailbox")
        assertEquals(0, rule.onAllNodesWithContentDescription("Archive").fetchSemanticsNodes().size)
        rule.onNodeWithContentDescription("Snooze").assertIsDisplayed()      // snooze is on the phone, it needs no permission
    }

    @Test fun filtersNarrowTheList() {
        show()
        waitText("Dinner on Friday?")
        rule.onNodeWithText("Starred").performClick()
        waitText("Birthday plans"); waitGone("Dinner on Friday?")
        rule.onNodeWithText("Starred").performClick()
        rule.onAllNodesWithText("Work")[0].performClick()   // the chip comes before the rows that also name their account
        waitGone("Dinner on Friday?"); waitText("Quarterly report draft")
    }

    @Test fun snoozingShowsTheBannerAndBringsItBack() {
        val s = show()
        waitText("Quarterly report draft")
        s.controller.snooze(s.controller.inbox.value.items.first(), io.github.enricof64.eri.mail.SnoozePreset.HOURS_3)
        waitText("snoozed on this phone")
        rule.onNodeWithText("Show").performClick()
        waitText("Back ")
        rule.onNodeWithText("Bring back").performClick()
    }

    @Test fun searchFindsAcrossMailboxes() {
        show()
        waitText("Dinner on Friday?")
        rule.onNodeWithContentDescription("Search").performClick()
        waitText("Try from:bob")
        rule.onNode(hasSetTextAction()).performTextInput("report")
        waitText("Quarterly report draft")
        assertEquals(0, rule.onAllNodesWithText("Dinner on Friday?").fetchSemanticsNodes().size)
    }

    @Test fun settingsShowTheCacheSizeAndTheLock() {
        val s = show()
        waitText("Dinner on Friday?")
        rule.onNodeWithContentDescription("Settings").performClick()
        waitText("Mail kept on this phone")
        rule.onNodeWithText("The last 12 months").performClick()
        rule.waitUntil(5_000) { s.controller.inbox.value.cacheSize == CacheSize.MONTHS_12 }
        rule.onNodeWithText("Lock the app").assertExists()
        rule.onAllNodesWithText("Read only (turn on organising in ERI Brain)")[0].assertExists()
    }

    @Test fun theLockScreenShowsAndNothingElse() {
        rule.setContent { BrainTheme { LockScreen(AppLockController.off(), LockReason.FAILED) } }
        rule.onNodeWithText("ERI Mail is locked").assertIsDisplayed()
        rule.onNodeWithText("Unlock").assertIsDisplayed()
        assertEquals(0, rule.onAllNodesWithText("Dinner on Friday?").fetchSemanticsNodes().size)
    }

    @Test fun offlineShowsTheBannerAndTheSavedCopy() {
        val backend = io.github.enricof64.eri.mail.FakeMailBackend({ now })
        val cache = io.github.enricof64.eri.mail.MemoryMailCache()
        val repo = io.github.enricof64.eri.mail.MailRepository(backend, cache, { now })
        val c = io.github.enricof64.eri.mail.MailController(repo, scope) { now }
        val session = MailSession(c, repo, demo = false)
        show(session)
        waitText("Dinner on Friday?")
        backend.offline = true
        c.refresh()
        waitText("Offline: showing the mail saved on this phone.")
        rule.onNodeWithText("Dinner on Friday?").assertIsDisplayed()
        c.act(c.inbox.value.items.first { it.cid == "c01" }, MailOp.STAR)
        waitText("1 changes waiting")
    }
}
