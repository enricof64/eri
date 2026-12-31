// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The drawer, folders, compose, AI assist and bulk actions over the fake server (invented data only). */
class MailMvpTest {
    private var now = 1_798_000_000_000L
    private val backend = FakeMailBackend({ now })
    private val repo = MailRepository(backend, MemoryMailCache(), { now })

    private suspend fun TestScope.started(): MailController { val c = MailController(repo, this) { now }; c.start(); advanceUntilIdle(); return c }

    @Test fun anAgentMailboxListsItsRealAddressAndItsAliasesAsDistinctAddresses() {
        val box = MailboxInfo(id = "a", label = "Nova", address = "assistant@example.org", ownerKind = "agent",
            identity = MailboxIdentity("Nova", "assistant@example.org", listOf("nova@example.org", "ASSISTANT@example.org")))
        assertEquals(listOf("assistant@example.org", "nova@example.org"), box.addresses)
        assertEquals(listOf("a@example.org"), MailboxInfo(id = "b", address = "a@example.org").addresses)
    }

    // ── drawer selection ────────────────────────────────────────────────────────

    @Test fun allAccountsNeverListsAnAgentMailbox() = runTest {
        val c = started()
        assertTrue(c.inbox.value.items.none { it.mailbox.id == "nova" })
        assertEquals(listOf("nova"), c.inbox.value.agents.map { it.id })
    }

    @Test fun pickingAFolderListsThatFolderOnlyAndLoadsTheCounts() = runTest {
        val c = started()
        c.select(MailSelection.Folder("home", "Sent")); advanceUntilIdle()
        assertEquals(listOf("s01"), c.inbox.value.items.map { it.cid })
        assertEquals(listOf("home"), c.inbox.value.filter.accounts)
        assertEquals(1, c.inbox.value.folders["home"]!!.first { it.role == "sent" }.total)
        c.select(MailSelection.Folder("home")); advanceUntilIdle()           // the Inbox of one account
        assertTrue(c.inbox.value.items.isNotEmpty() && c.inbox.value.items.all { it.mailbox.id == "home" && it.inInbox })
    }

    @Test fun aFolderNeverTouchesTheOfflineInbox() = runTest {
        val c = started()
        val inboxCount = c.inbox.value.items.size
        c.select(MailSelection.Folder("home", "Trash")); advanceUntilIdle()
        backend.offline = true
        c.select(MailSelection.AllAccounts); advanceUntilIdle()
        assertEquals(inboxCount, c.inbox.value.items.size, "the Inbox is still all there offline")
        c.select(MailSelection.Folder("home", "Trash")); advanceUntilIdle()
        assertTrue(c.inbox.value.items.isEmpty()); assertEquals(MailErrorKind.NETWORK, c.inbox.value.error?.kind, "a folder is online only and says so")
    }

    @Test fun anAgentMailboxIsReadThroughItsOwnRoute() = runTest {
        val c = started()
        c.select(MailSelection.Folder("nova")); advanceUntilIdle()
        assertEquals(listOf("n01"), c.inbox.value.items.map { it.cid })
        c.open(c.inbox.value.items.single()); advanceUntilIdle()
        assertTrue(c.thread.value!!.messages.single().text!!.contains("receipts"))
        assertFalse(c.inbox.value.canWrite("nova"), "agent mailboxes are read only")
    }

    @Test fun smartViewsMapToFilters() {
        assertTrue(MailSelection.filterOf(MailSelection.SmartView(MailSelection.Smart.STARRED)).starredOnly)
        assertTrue(MailSelection.filterOf(MailSelection.SmartView(MailSelection.Smart.TO_READ)).unreadOnly)
        assertEquals("needs_reply", MailSelection.filterOf(MailSelection.SmartView(MailSelection.Smart.TO_REPLY)).view)
        assertNull(MailSelection.filterOf(MailSelection.Folder("home")).container, "the Inbox of an account is the plain inbox")
        assertEquals("Sent", MailSelection.filterOf(MailSelection.Folder("home", "Sent")).container)
    }

    @Test fun searchIsScopedToTheOpenAccountOrEverywhere() = runTest {
        val c = started()
        c.select(MailSelection.Folder("work")); advanceUntilIdle()
        c.runSearch("note", everywhere = false); advanceUntilIdle()
        assertTrue(c.search.value.items.isNotEmpty() && c.search.value.items.all { it.mailbox.id == "work" })
        c.runSearch("note", everywhere = true); advanceUntilIdle()
        assertTrue(c.search.value.items.map { it.mailbox.id }.toSet().size > 1)
    }

    // ── multi-select and trash ──────────────────────────────────────────────────

    @Test fun bulkTrashMovesEveryTickedConversationAndUndoBringsThemBack() = runTest {
        val c = started()
        val two = c.inbox.value.items.filter { it.mailbox.id == "home" }.take(2)
        two.forEach(c::toggleSelected)
        assertTrue(c.inbox.value.selecting)
        c.bulk(MailOp.TRASH); advanceUntilIdle()
        assertTrue(c.inbox.value.items.none { it.key in two.map { t -> t.key } }); assertFalse(c.inbox.value.selecting)
        val n = assertIs<MailNotice.Bulk>(c.notice.value); assertEquals(2, n.count)
        c.select(MailSelection.Folder("home", "Trash")); advanceUntilIdle()
        assertTrue(c.inbox.value.items.map { it.cid }.containsAll(two.map { it.cid }))
        c.select(MailSelection.AllAccounts); advanceUntilIdle()
        c.undo(n); advanceUntilIdle()
        assertTrue(c.inbox.value.items.map { it.cid }.containsAll(two.map { it.cid }))
    }

    // ── compose: quoting, headers, signature ────────────────────────────────────

    @Test fun aReplyRemembersItsThreadSoTheAiDraftCanReadAllOfIt() = runTest {
        val cc = composer(); val msg = backend.convs.first { it.cid == "c01" }.messages.first()
        cc.start("home", ComposeMode.REPLY, msg.id, threadId = "t-c01"); assertEquals("t-c01", cc.state.value!!.threadId)
        advanceUntilIdle(); assertEquals("t-c01", cc.state.value!!.threadId, "still there once the card is loaded")
    }

    private fun TestScope.composer(autosave: Long = 0, replaces: Boolean = false) = ComposeController(backend, this, { now }, autosave, { replaces })

    @Test fun replyQuotesTheOriginalThreadsItAndKeepsTheSignatureOnceAboveTheQuote() = runTest {
        val cc = composer(); val msg = backend.convs.first { it.cid == "c01" }.messages.first()
        cc.start("home", ComposeMode.REPLY, msg.id); advanceUntilIdle()
        val s = cc.state.value!!
        assertEquals(ComposePhase.EDITING, s.phase)
        assertEquals(listOf("bob@example.org"), s.to); assertEquals("Re: Dinner on Friday?", s.subject)
        assertTrue(s.body.contains("> Hi Alice"), "the original is quoted")
        assertEquals(1, Regex("-- \nAlice").findAll(s.body).count(), "the signature is there exactly once")
        assertTrue(s.body.indexOf("-- \nAlice") < s.body.indexOf("wrote:"), "signature above the quote")
        val card = backend.cards[s.cardId]!!
        assertEquals("<${msg.id}@example.org>", card.inReplyTo); assertEquals(card.inReplyTo, card.references)
    }

    @Test fun replyAllDropsMyOwnAddressAndForwardNeverDoublesThePrefix() = runTest {
        backend.add("home", "c90", "Re: Plans", MailAddress("Bob Rossi", "bob@example.org"), 5, "Plans text")
        val i = backend.convs.indexOfFirst { it.cid == "c90" }
        backend.convs[i].messages[0] = backend.convs[i].messages[0].copy(to = listOf("alice@example.org", "dana@example.org"), cc = listOf("carla@work.example.org"))
        val id = backend.convs[i].messages[0].id
        val cc = composer(); cc.start("home", ComposeMode.REPLY_ALL, id); advanceUntilIdle()
        assertEquals(listOf("dana@example.org", "carla@work.example.org"), cc.state.value!!.cc)
        assertEquals("Re: Plans", cc.state.value!!.subject, "no Re: Re:")
        cc.start("home", ComposeMode.FORWARD, id); advanceUntilIdle()
        assertEquals("Fwd: Re: Plans", cc.state.value!!.subject); assertTrue(cc.state.value!!.to.isEmpty())
        assertTrue(cc.state.value!!.body.contains("Forwarded message"))
    }

    @Test fun anAgentMailboxAndAReadOnlyOneCannotCompose() = runTest {
        val cc = composer()
        cc.start("nova", ComposeMode.NEW); advanceUntilIdle()
        assertEquals(ComposePhase.FAILED_TO_START, cc.state.value!!.phase); assertEquals("mail.unsupported", cc.state.value!!.error!!.code)
        cc.start("old", ComposeMode.NEW); advanceUntilIdle()
        assertEquals("mail.reply_not_enabled", cc.state.value!!.error!!.code)
    }

    @Test fun recipientsAreValidatedAndSuggestedFromTheContacts() = runTest {
        val cc = composer(); cc.start("home", ComposeMode.NEW); advanceUntilIdle()
        assertFalse(cc.addTo("not an address")); assertTrue(cc.addTo("Bob <bob@example.org>")); assertTrue(cc.addTo("bob@example.org"))
        assertEquals(listOf("bob@example.org"), cc.state.value!!.to, "no duplicates")
        cc.suggestFor("car"); advanceUntilIdle()
        assertEquals(listOf("Carla Mendes"), cc.state.value!!.suggestions.map { it.display })
        backend.featureFlags = backend.featureFlags.copy(contacts = false)
        cc.suggestFor("car"); advanceUntilIdle()
        assertTrue(cc.state.value!!.suggestions.isEmpty(), "no address book, no suggestions")
    }

    // ── drafts, send, undo, discard ─────────────────────────────────────────────

    @Test fun aDraftThatCanBeReplacedIsAutosavedAfterAPauseAndOthersOnlyOnRequest() = runTest {
        val auto = composer(autosave = 5_000, replaces = true); auto.start("home", ComposeMode.NEW); advanceUntilIdle()
        auto.setBody("Hello"); advanceTimeBy(4_000); assertEquals(0, backend.drafts.size)
        auto.setBody("Hello Bob"); advanceTimeBy(4_000); assertEquals(0, backend.drafts.size, "typing again restarts the pause")
        advanceTimeBy(2_000); advanceUntilIdle()
        assertEquals(1, backend.drafts.size); assertEquals("Hello Bob", backend.drafts.single().body.substringBefore("\n\n-- "))
        assertFalse(auto.state.value!!.dirty); assertTrue(auto.state.value!!.draftSaved)

        val imap = composer(autosave = 5_000, replaces = false); imap.start("work", ComposeMode.NEW); advanceUntilIdle()
        imap.setBody("x"); advanceTimeBy(60_000); advanceUntilIdle()
        assertEquals(1, backend.drafts.size, "an IMAP save would append a copy every time: never automatic")
        imap.saveDraft(); advanceUntilIdle()
        assertEquals(2, backend.drafts.size)
    }

    @Test fun aFailedDraftSaveKeepsTheTextAndSaysWhy() = runTest {
        val cc = composer(); cc.start("home", ComposeMode.NEW); advanceUntilIdle()
        cc.setBody("keep me"); backend.failSendWith = MailError(MailErrorKind.REFUSED, "mail.draft")
        cc.saveDraft(); advanceUntilIdle()
        assertEquals("mail.draft", cc.state.value!!.error!!.code); assertTrue(cc.state.value!!.body.startsWith("keep me")); assertTrue(cc.state.value!!.dirty)
    }

    @Test fun sendNeedsARecipientThenStartsTheUndoWindowAndUndoBringsTheTextBack() = runTest {
        val cc = composer(); cc.start("home", ComposeMode.NEW); advanceUntilIdle()
        cc.setBody("Hi"); cc.send(); runCurrent()
        assertEquals("mail.no_recipient", cc.state.value!!.error!!.code); assertEquals(0, backend.sent.size)
        cc.addTo("bob@example.org"); cc.send(); runCurrent()
        assertNull(cc.state.value, "the screen closes"); val p = cc.pending.value!!
        assertEquals(now + 10_000, p.deadlineMs); assertEquals(1, backend.sent.size)
        cc.undoSend(); runCurrent()
        assertEquals(0, backend.sent.size); assertNull(cc.pending.value)
        assertEquals(ComposePhase.EDITING, cc.state.value!!.phase); assertEquals(listOf("bob@example.org"), cc.state.value!!.to); assertTrue(cc.state.value!!.body.startsWith("Hi"))
    }

    @Test fun theUndoWindowEndsByItself() = runTest {
        val cc = composer(); cc.start("home", ComposeMode.NEW); advanceUntilIdle()
        cc.addTo("bob@example.org"); cc.send(); runCurrent()
        assertTrue(cc.pending.value != null); advanceTimeBy(11_000); advanceUntilIdle()
        assertNull(cc.pending.value); assertEquals(1, backend.sent.size)
    }

    @Test fun aRefusedSendKeepsTheScreenOpenWithTheError() = runTest {
        val cc = composer(); cc.start("home", ComposeMode.NEW); advanceUntilIdle()
        cc.addTo("bob@example.org"); backend.failSendWith = MailError(MailErrorKind.REFUSED, "mail.send_off")
        cc.send(); advanceUntilIdle()
        assertEquals(ComposePhase.EDITING, cc.state.value!!.phase); assertEquals("mail.send_off", cc.state.value!!.error!!.code); assertNull(cc.pending.value)
    }

    @Test fun discardRemovesTheCard() = runTest {
        val cc = composer(); cc.start("home", ComposeMode.NEW); advanceUntilIdle()
        val id = cc.state.value!!.cardId; cc.setBody("x"); cc.discard(); advanceUntilIdle()
        assertNull(cc.state.value); assertFalse(id in backend.cards)
    }

    // ── AI assist ───────────────────────────────────────────────────────────────

    @Test fun assistGoesLoadingThenResultAndRegenerateAsksAgain() = runTest {
        val a = AssistController(backend, this)
        val req = AssistRequest("home", AssistMode.REPLY, "c01.m0", "say no", AssistTone.FRIENDLY)
        a.run(req); assertIs<AssistState.Loading>(a.state.value); advanceUntilIdle()
        val r = assertIs<AssistState.Result>(a.state.value); assertEquals("[reply/friendly] say no", r.text)
        a.regenerate(); advanceUntilIdle(); assertEquals(2, backend.assistCalls.size)
        a.dismiss(); assertIs<AssistState.Idle>(a.state.value)
    }

    @Test fun assistErrorsAreShownAndTheServerWithoutItIsUnavailable() = runTest {
        val a = AssistController(backend, this)
        backend.assistError = MailError(MailErrorKind.SERVER, "mail.assist_unavailable")
        a.run(AssistRequest("home", AssistMode.SUMMARIZE, "c01.m0")); advanceUntilIdle()
        assertTrue(assertIs<AssistState.Failed>(a.state.value).unavailable)
        backend.assistError = MailError(MailErrorKind.NETWORK, "network")
        a.regenerate(); advanceUntilIdle()
        assertFalse(assertIs<AssistState.Failed>(a.state.value).unavailable, "a dead network is not «assist unavailable»")
        backend.assistError = null; backend.featureFlags = backend.featureFlags.copy(assistDraft = false)
        a.regenerate(); advanceUntilIdle(); assertTrue(assertIs<AssistState.Failed>(a.state.value).unavailable, "an older server answers 404")
    }

    @Test fun anAssistTextGoesAboveTheQuoteAndUndoPutsTheOldBodyBack() = runTest {
        val cc = composer(); cc.start("home", ComposeMode.REPLY, "c01.m0"); advanceUntilIdle()
        val before = cc.state.value!!.body
        cc.applyAssist("Thursday works instead.", null, replace = false)
        val b = cc.state.value!!.body
        assertTrue(b.startsWith("Thursday works instead.")); assertTrue(b.contains("-- \nAlice")); assertTrue(b.contains("> Hi Alice"))
        cc.undoAssist(); assertEquals(before, cc.state.value!!.body)
        cc.setBody("I cant do tuesday" + b.substring(b.indexOf("\n\n-- \n"))); cc.applyAssist("I can't do Tuesday.", null, replace = true)
        assertTrue(cc.state.value!!.body.startsWith("I can't do Tuesday.\n\n-- \nAlice"))
    }

    @Test fun ownTextIsWhatIsAboveTheSignatureAndTheQuote() {
        assertEquals("Hello", MailQuote.ownPart("Hello\n\n-- \nAlice\n\nOn 2026-12-01, Bob wrote:\n> x"))
        assertEquals("Hello", MailQuote.ownPart("Hello\n\nOn 2026-12-01, Bob wrote:\n> x"))
        assertEquals("Hello world", MailQuote.ownPart("Hello world"))
        assertEquals("New\n\n-- \nA", MailQuote.replaceOwn("Old\n\n-- \nA", "New"))
    }

    // ── the filter client and the wire bodies ───────────────────────────────────

    @Test fun filterFeedbackAndPolicyOnlyWorkWhereTheServerHasThem() = runTest {
        assertFalse(repo.features().mailFilter)
        backend.featureFlags = backend.featureFlags.copy(mailFilter = true)
        assertTrue(repo.features().mailFilter)
        backend.filterFeedback("home", "c01.m0", FilterAction.NEVER_NOTIFY)
        assertEquals(Triple("home", "c01.m0", FilterAction.NEVER_NOTIFY), backend.feedback.single())
        backend.setFilterPolicy(FilterPolicy("home", notify = "none"))
        assertEquals("none", backend.filterPolicy("home").notify)
        val item = ConversationItem("c", labels = listOf("INBOX", "important"), needsReply = true, category = "promo")
        assertEquals(listOf("needs_reply", "important", "promotions"), FilterLabels.of(item))
        assertEquals(listOf("updates"), FilterLabels.of(ConversationItem("d", category = "notification")))
    }

    @Test fun openingAConversationKeepsTheHtmlFlagAndFromChoicesAreFilledFromTheCard() = runTest {
        val i = backend.convs.indexOfFirst { it.cid == "c01" }
        backend.convs[i].messages.indices.forEach { k -> backend.convs[i].messages[k] = backend.convs[i].messages[k].copy(hasHtml = true) }
        val c = started()
        c.open(c.inbox.value.items.first { it.cid == "c01" }); advanceUntilIdle()
        assertTrue(c.thread.value!!.messages.last().hasHtml, "the Show formatted button needs it")
        val cc = composer(); cc.start("home", ComposeMode.NEW); advanceUntilIdle()
        assertTrue(cc.state.value!!.fromOptions.isNotEmpty())
    }

    @Test fun anInboxRowIsNotTheUnreadFlickerOfAFolder() = runTest {
        val c = started()
        c.select(MailSelection.Folder("home", "Sent"))
        assertTrue(c.inbox.value.loading, "no «empty» flash while the folder is being read")
        advanceUntilIdle(); assertFalse(c.inbox.value.loading)
    }

    @Test fun settingsSurviveClearingTheCopy() = runTest {
        val c = started()
        c.setSwipe(true, SwipeAction.TRASH); c.setTone(AssistTone.FORMAL)
        c.clearCopy(); advanceUntilIdle()
        val c2 = MailController(repo, this) { now }; c2.start(); advanceUntilIdle()
        assertEquals(SwipeAction.TRASH, c2.inbox.value.swipeRight); assertEquals(AssistTone.FORMAL, c2.inbox.value.tone)
    }

    @Test fun theServersFeatureKeysAreRead() {
        val f = io.github.enricof64.eri.shared.model.BrainJson.decodeFromString(MailFeatures.serializer(), """{"invites":false,"contacts":true,"mail_assist":true,"mail_filter":true,"templates":true}""")
        assertTrue(f.contacts && f.assistDraft && f.mailFilter)
        assertFalse(io.github.enricof64.eri.shared.model.BrainJson.decodeFromString(MailFeatures.serializer(), "{}").assistDraft, "absent = off")
    }

    @Test fun theAssistBodyCarriesOnlyTheContractKeys() {
        val b = NativeMailBackend.assistBody(AssistRequest("home", AssistMode.REWRITE, null, "shorter", AssistTone.SHORT, "some text")).jsonObject
        assertEquals(setOf("account_id", "mode", "instruction", "tone", "current_text"), b.keys)
        assertEquals("rewrite", b["mode"]!!.jsonPrimitive.content); assertEquals("short", b["tone"]!!.jsonPrimitive.content)
        assertEquals(setOf("account_id", "mode"), NativeMailBackend.assistBody(AssistRequest("home", AssistMode.NEW)).keys)
    }

    @Test fun assistUnavailableFromTheServerBecomesOneStableCode() {
        val e = NativeMailBackend.failure(503, """{"error":{"code":"assist_unavailable","message":"x"}}""")
        assertEquals("mail.assist_unavailable", e.code)
    }
}

class FolderTreeTest {
    private val all = FakeMailBackend().folderList.shuffled()

    @Test fun standardFoldersComeFirstInAFixedOrderThenTheTree() {
        val rows = FolderTree.build(all)
        assertEquals(listOf("inbox", "drafts", "sent", "archive", "spam", "trash"), rows.take(6).map { it.folder.role })
        assertEquals(listOf("Projects", "2026"), rows.drop(6).map { it.label })
        assertEquals(listOf(0, 1), rows.drop(6).map { it.depth }); assertTrue(rows[6].hasChildren); assertFalse(rows[7].hasChildren)
    }

    @Test fun aCollapsedParentHidesItsChildren() {
        assertEquals(7, FolderTree.build(all, setOf("Projects")).size)
    }

    @Test fun filterFeedbackIsOfferedOnPersonalMailboxesOnly() {
        val person = MailboxInfo(id = "p1", address = "nova@example.org")
        val agent = MailboxInfo(id = "a1", address = "luna@example.org", ownerKind = "agent")
        assertTrue(person.canTeachFilter)
        assertFalse(agent.canTeachFilter)
    }
}
