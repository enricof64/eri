// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.performTextInput
import androidx.compose.ui.test.onAllNodesWithContentDescription
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onLast
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.test.printToString
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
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
import kotlinx.coroutines.cancel
import org.junit.After
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.shadows.ShadowLooper
import java.util.concurrent.TimeUnit
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** The screens over the demo session (FakeMailBackend, invented data) on the JVM through Robolectric: list, filters, conversation, actions, search, settings, lock. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], qualifiers = "w411dp-h891dp")
class MailUiTest {
    @get:Rule val rule = createComposeRule()
    private val now = 1_798_000_000_000L
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)

    @After fun stopTheSessionWork() { scope.cancel() }

    private fun env(lock: AppLockController = AppLockController.off()) = MailAppEnv(
        BrainRepository(PersistentProfileStore(InMemoryKeyValueStorage(), InMemorySecretStorage()), brainHttpClient(MockEngine { respond("{}") })),
        cacheFor = { io.github.enricof64.eri.mail.MemoryMailCache() }, nowMs = { now }, appLock = lock,
    )

    private fun show(session: MailSession = MailSession.demo(scope, { now }), lock: AppLockController = AppLockController.off()): MailSession {
        cur = session
        rule.setContent { androidx.compose.runtime.CompositionLocalProvider(io.github.enricof64.eri.ui.components.LocalOrbAnimationsEnabled provides false) { BrainTheme { MailRoot(env(lock), session, onLeave = {}) } } }
        return session
    }

    private var cur: MailSession? = null
    private fun dbg(): String = cur?.let { val st = it.controller.inbox.value; "items=${st.items.size} loading=${st.loading} refreshing=${st.refreshing} err=${st.error} off=${st.offline} acc=${st.accounts.size} inboxCalls=${(it.repo.backend as? io.github.enricof64.eri.mail.FakeMailBackend)?.inboxCalls} filter=${st.filter}" } ?: ""
    // The session's work runs on the main looper, the thread of the composition, so that no state is written from another thread in the middle of a
    // composition (a race that crashed setContent with a NullPointerException inside Compose now and then). The looper is paused: its clock only
    // moves when the test moves it, so the delays of the controller (read marks, undo windows) are driven here.
    private fun await(cond: () -> Boolean) = rule.waitUntil(5_000) { ShadowLooper.idleMainLooper(50, TimeUnit.MILLISECONDS); cond() }

    private fun wait(what: String, cond: () -> Boolean) = try { await(cond) } catch (e: androidx.compose.ui.test.ComposeTimeoutException) {
        throw AssertionError("waiting for $what; " + dbg() + " on screen: " + rule.onRoot().printToString(60).lines().filter { it.contains("Text =") || it.contains("Selected") }.joinToString("\n"), e)
    }
    private fun waitText(t: String) = wait("text $t") { rule.onAllNodesWithText(t, substring = true).fetchSemanticsNodes().isNotEmpty() }
    private fun waitGone(t: String) = wait("gone $t") { rule.onAllNodesWithText(t, substring = true).fetchSemanticsNodes().isEmpty() }

    @Test fun theInboxMergesTheMailboxesAndSaysItIsADemo() {
        val sess = show()
        try { waitText("Dinner on Friday?") } catch (e: AssertionError) { val st = sess.controller.inbox.value; throw AssertionError("sel=" + st.selection + " filter=" + st.filter + " items=" + st.items.size + " err=" + st.error + " off=" + st.offline + " loading=" + st.loading + " acc=" + st.accounts.size, e) }
        rule.onNodeWithText("Demo: invented mail. Nothing here is real and nothing leaves this phone.").assertIsDisplayed()
        rule.onNodeWithText("Quarterly report draft").assertIsDisplayed()
        rule.onNodeWithText("Reunion photos").assertIsDisplayed()          // a third mailbox, read-only
        rule.onAllNodesWithText("All accounts")[0].assertIsDisplayed()
    }

    @Test fun openingAConversationShowsItsTextAndReadsIt() {
        val s = show()
        waitText("Dinner on Friday?")
        rule.onNodeWithText("Dinner on Friday?").performClick()
        waitText("are we still on for Friday at eight")
        rule.onNodeWithContentDescription("Archive").assertIsDisplayed()
        await { s.controller.inbox.value.items.none { it.cid == "c01" && it.isUnread } }
    }

    @Test fun archivingFromTheConversationLeavesTheListAndTheSnackbarUndoesIt() {
        val backend = io.github.enricof64.eri.mail.FakeMailBackend({ now })
        val repo = io.github.enricof64.eri.mail.MailRepository(backend, io.github.enricof64.eri.mail.MemoryMailCache(), { now })
        val c = io.github.enricof64.eri.mail.MailController(repo, scope) { now }
        show(MailSession.build(repo, scope, { now }, demo = true, c = c))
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

    @Test fun theBannerOffersTurnOnButNothingChangesUntilTheDialogIsConfirmed() {
        val backend = io.github.enricof64.eri.mail.FakeMailBackend({ now })
        val repo = io.github.enricof64.eri.mail.MailRepository(backend, io.github.enricof64.eri.mail.MemoryMailCache(), { now })
        val c = io.github.enricof64.eri.mail.MailController(repo, scope) { now }
        show(MailSession.build(repo, scope, { now }, demo = true, c = c))
        waitText("Reunion photos")
        rule.onNodeWithText("Reunion photos").performClick()
        waitText("Changes to this mailbox are off, so read marks, archive and star are not available.")
        rule.onAllNodesWithText("Turn on")[0].performClick()
        waitText("Let ERI organise this mailbox")
        assertTrue(backend.flagCalls.isEmpty(), "opening the explanation changes nothing")
        rule.onNodeWithText("Not now").performClick()
        rule.waitForIdle()
        assertTrue(backend.flagCalls.isEmpty(), "declining changes nothing")
        rule.onAllNodesWithText("Turn on")[0].performClick()
        waitText("Let ERI organise this mailbox")
        rule.onAllNodesWithText("Turn on").onLast().performClick()
        await { backend.flagCalls.isNotEmpty() }
        assertEquals(listOf(Triple("old", io.github.enricof64.eri.mail.MailboxFlag.WRITE, true)), backend.flagCalls)
    }

    @Test fun aReadOnlyMailboxOffersNoStarAndExplainsInTheConversation() {
        show()
        waitText("Reunion photos")
        rule.onNodeWithText("Reunion photos").performClick()
        waitText("Changes to this mailbox are off, so read marks, archive and star are not available.")
        assertEquals(0, rule.onAllNodesWithContentDescription("Archive").fetchSemanticsNodes().size)
        rule.onNodeWithContentDescription("More").performClick()
        rule.onNodeWithText("Snooze").assertIsDisplayed()                    // snooze is on the phone, it needs no permission
    }

    @Test fun theDrawerNarrowsTheListBySmartViewAndAccount() {
        show()
        waitText("Dinner on Friday?")
        rule.onNodeWithContentDescription("Open the menu").performClick()
        rule.onNodeWithText("AI agent mailboxes").assertExists()               // the agents' mailboxes have their own section, apart from the accounts
        rule.onNodeWithText("Starred").performClick()
        waitText("Birthday plans"); waitGone("Dinner on Friday?")
        rule.onNodeWithContentDescription("Open the menu").performClick()
        rule.onNodeWithText("Work").performClick()
        waitGone("Dinner on Friday?"); waitText("Quarterly report draft")
        // the account's folders are listed with the standard names
        rule.onNodeWithContentDescription("Open the menu").performClick()
        waitText("Sent"); waitText("Trash")
    }

    @Test fun anAgentMailboxIsReadOnlyAndHasNoWriteButton() {
        val sess = show()
        waitText("Dinner on Friday?")
        rule.onNodeWithContentDescription("Open the menu").performClick()
        rule.onNodeWithText("Nova (assistant)").performClick()
        try { waitText("Weekly summary") } catch (e: AssertionError) { val st = sess.controller.inbox.value; throw AssertionError("sel=" + st.selection + " filter=" + st.filter + " items=" + st.items.size + " err=" + st.error + " off=" + st.offline + " loading=" + st.loading, e) }
        assertEquals(0, rule.onAllNodesWithText("Write").fetchSemanticsNodes().size)
    }

    @Test fun replyOpensTheComposerWithTheQuoteAndSendingStartsTheUndoWindow() {
        val s = show()
        waitText("Dinner on Friday?")
        rule.onNodeWithText("Dinner on Friday?").performClick()
        waitText("are we still on for Friday at eight")
        rule.onNodeWithText("Reply").performClick()
        waitText("Re: Dinner on Friday?")
        await { s.compose.state.value?.body?.contains("> Hi Alice") == true }
        rule.onNodeWithText("Send").performClick()
        waitText("Message sent")
        rule.onNodeWithText("Undo").performClick()
        await { s.compose.state.value != null }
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
        rule.onNodeWithContentDescription("Open the menu").performClick()
        rule.onNodeWithContentDescription("Settings").performClick()
        rule.mainClock.advanceTimeBy(800)                                    // the drawer slides shut: its scrim would take the next tap
        waitText("Mail kept on this phone")
        rule.onNodeWithText("The last 12 months").performScrollTo().performClick()
        await { s.controller.inbox.value.cacheSize == CacheSize.MONTHS_12 }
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
        val session = MailSession.build(repo, scope, { now }, demo = false, c = c)
        show(session)
        waitText("Dinner on Friday?")
        backend.offline = true
        c.refresh()
        waitText("Offline: showing the mail saved on this phone.")
        rule.onNodeWithText("Dinner on Friday?").assertIsDisplayed()
        c.act(c.inbox.value.items.first { it.cid == "c01" }, MailOp.STAR)
        waitText("1 changes waiting")
    }

    @Test fun eachMessageHasItsOwnReplyArrowAndMenuAndTheBarHasThePillButtons() {
        val s = show()
        waitText("Dinner on Friday?")
        rule.onNodeWithText("Dinner on Friday?").performClick()
        waitText("are we still on for Friday at eight")
        rule.onNodeWithText("Reply").assertIsDisplayed()          // the main action, with its word
        rule.onNodeWithContentDescription("Forward").assertIsDisplayed()      // the two others are icons
        rule.onNodeWithContentDescription("Reply to this message").assertIsDisplayed()
        rule.onNodeWithContentDescription("Message options").performClick()
        listOf("Mark as unread from here", "Show original", "Copy text").forEach { rule.onNodeWithText(it).assertIsDisplayed() }
        rule.onNodeWithText("Show original").performClick()
        waitText("Original message")
        waitText("Hi, are we still on for Friday at eight?")
        assertTrue((s.repo.backend as io.github.enricof64.eri.mail.FakeMailBackend).sourceCalls.isNotEmpty())
    }

    @Test fun replyArrowOnAMessageOpensTheComposerOnThatMessage() {
        val s = show()
        waitText("Dinner on Friday?")
        rule.onNodeWithText("Dinner on Friday?").performClick()
        waitText("are we still on for Friday at eight")
        rule.onNodeWithContentDescription("Reply to this message").performClick()
        await { s.compose.state.value != null }
    }

    @Test fun starringOneMessageGoesToTheServerAndChangesTheIcon() {
        val s = show()
        waitText("Dinner on Friday?")
        rule.onNodeWithText("Dinner on Friday?").performClick()
        waitText("are we still on for Friday at eight")
        rule.onNodeWithContentDescription("Star this message").performClick()
        await { s.controller.thread.value?.messages?.any { "flagged" in it.flags } == true }
        rule.onNodeWithContentDescription("Remove the star from this message").assertIsDisplayed()
    }

    @Test fun extractWithEriProposesAndOnlyATapCreatesAnything() {
        val s = show()
        waitText("Dinner on Friday?")
        rule.onNodeWithText("Dinner on Friday?").performClick()
        waitText("are we still on for Friday at eight")
        val fake = s.repo.backend as io.github.enricof64.eri.mail.FakeMailBackend
        rule.onNodeWithText("Find dates, tasks and promises").performClick()
        waitText("Dinner with Nova")
        assertEquals(listOf("run"), fake.extractCalls)                       // asked, nothing created yet
        rule.onNodeWithText("Add to calendar").performClick()
        waitText("Done")
        assertEquals(listOf("run", "accept:d1"), fake.extractCalls)
        rule.onNodeWithText("Create task").assertIsDisplayed()               // the other proposal still waits for its own tap
    }

    @Test fun aReadOnlyMailboxHasNoReplyBarNoMessageStarAndNoReplyArrow() {
        show()
        waitText("Reunion photos")
        rule.onNodeWithText("Reunion photos").performClick()
        waitText("Changes to this mailbox are off")
        assertEquals(0, rule.onAllNodesWithContentDescription("Star this message").fetchSemanticsNodes().size)
        assertEquals(0, rule.onAllNodesWithContentDescription("Reply to this message").fetchSemanticsNodes().size)
        assertEquals(0, rule.onAllNodesWithContentDescription("Forward").fetchSemanticsNodes().size)
    }
}
