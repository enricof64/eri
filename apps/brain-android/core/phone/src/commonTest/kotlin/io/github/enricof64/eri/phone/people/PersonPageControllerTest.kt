// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.people

import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.PeopleTransport
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** A transport that answers from a table of paths, records every write, and can refuse a path. */
private class Fake : PeopleTransport {
    val answers = HashMap<String, JsonElement>()
    val refuse = HashMap<String, Int>()
    val sent = ArrayList<Triple<String, String, JsonObject?>>()
    val gets = ArrayList<String>()
    var offline = false

    override suspend fun get(path: String): JsonElement {
        gets += path
        if (offline) throw BrainApiException(0, "network", "down")
        refuse[path.substringBefore('?')]?.let { throw BrainApiException(it, "x", "refused") }
        return answers[path.substringBefore('?')] ?: answers[path] ?: JsonObject(emptyMap())
    }

    override suspend fun send(verb: String, path: String, body: JsonObject?): JsonElement {
        sent += Triple(verb, path, body)
        if (offline) throw BrainApiException(0, "network", "down")
        refuse["$verb $path"]?.let { throw BrainApiException(it, "x", "refused") }
        return answers["$verb $path"] ?: JsonNull
    }
}

@OptIn(ExperimentalCoroutinesApi::class)
class PersonPageControllerTest {
    private fun j(s: String) = Json.parseToJsonElement(s)

    private class Memory : PersonPageCache {
        val map = HashMap<Long, Pair<String, Long>>()
        override fun get(personId: Long) = map[personId]
        override fun put(personId: Long, cardJson: String) { map[personId] = cardJson to 1L }
    }

    private fun TestScope.ctl(f: Fake, cache: PersonPageCache? = null) =
        PersonPageController(4, f, backgroundScope, { "2026-12-28" }, { 2026 }, { 5L }, { "it" }, cache)

    private fun base() = Fake().apply {
        answers["/v1/app/people/4/card"] = j("""{"person_id":4,"first_name":"Dora","last_name":"Moretti","name":"Dora Moretti","summary":{"text":"Calls on Sundays.","pinned":false},"important":{"relations":[],"commitments":[],"notes":[]}}""")
        answers["/v1/app/people/4/tree"] = j("""{"relations":[{"person_id":2,"name":"Bruno","is":"child","source":"proposed","scope":"others"}],"among_others":[]}""")
        answers["/v1/app/people/relations"] = j("""{"relations":[{"id":3,"person_id":4,"other_id":2,"type":"parent"}]}""")
        answers["/v1/app/people/4/interactions"] = j("""{"interactions":[]}""")
        answers["/v1/app/people/4/commitments"] = j("""{"commitments":[]}""")
        answers["/v1/app/people/4/heatmap"] = j("""{"year":2026,"days":[]}""")
        answers["/v1/app/people/4/photos"] = j("""{"linked":false,"assets":[]}""")
    }

    @Test fun everyPartLoadsOnItsOwn() = runTest(UnconfinedTestDispatcher()) {
        val c = ctl(base()); c.start(); advanceUntilIdle()
        val s = c.state.value
        assertIs<Part.Ready<*>>(s.card); assertIs<Part.Ready<*>>(s.tree); assertIs<Part.Ready<*>>(s.interactions)
        assertIs<Part.Ready<*>>(s.commitments); assertIs<Part.Ready<*>>(s.heat); assertIs<Part.Ready<*>>(s.photos)
        assertEquals("Calls on Sundays.", s.summary?.text)
        assertTrue(s.summary!!.machine)
    }

    @Test fun aPartThatIsOffDisappearsAndTheOthersStay() = runTest(UnconfinedTestDispatcher()) {
        val f = base().apply { refuse["/v1/app/people/4/tree"] = 404; refuse["/v1/app/people/4/photos"] = 403; refuse["/v1/app/people/4/heatmap"] = 500 }
        val c = ctl(f); c.start(); advanceUntilIdle()
        val s = c.state.value
        assertEquals(Part.Off, s.tree); assertEquals(Part.Off, s.photos)
        assertEquals(Part.Failed(false), s.heat)
        assertIs<Part.Ready<*>>(s.card); assertIs<Part.Ready<*>>(s.commitments)
    }

    @Test fun offlineShowsTheSavedCopyAndSaysSo() = runTest(UnconfinedTestDispatcher()) {
        val mem = Memory().apply { put(4, """{"person_id":4,"first_name":"Dora","name":"Dora Moretti"}""") }
        val f = base().apply { offline = true }
        val c = ctl(f, mem); c.start(); advanceUntilIdle()
        val s = c.state.value
        assertIs<Part.Ready<*>>(s.card)
        assertNotNull(s.cachedAt)
        assertEquals(Part.Failed(true), s.tree)
    }

    @Test fun noSavedCopyAndNoServerIsAFailedCardNotAnEmptyOne() = runTest(UnconfinedTestDispatcher()) {
        val c = ctl(base().apply { offline = true }); c.start(); advanceUntilIdle()
        assertEquals(Part.Failed(true), c.state.value.card)
    }

    @Test fun aFreshCardIsSavedForOffline() = runTest(UnconfinedTestDispatcher()) {
        val mem = Memory()
        val c = ctl(base(), mem); c.start(); advanceUntilIdle()
        assertNotNull(mem.get(4))
        assertNull(c.state.value.cachedAt)
    }

    @Test fun anEmptySummaryIsADeleteNeverAPut() = runTest(UnconfinedTestDispatcher()) {
        val f = base(); val c = ctl(f); c.start(); advanceUntilIdle()
        c.saveSummary("   "); advanceUntilIdle()
        assertEquals("DELETE", f.sent.last().first)
        c.saveSummary(" My words "); advanceUntilIdle()
        assertEquals("PUT", f.sent.last().first)
        assertEquals("""{"text":"My words"}""", f.sent.last().third.toString())
    }

    @Test fun confirmingAProposalFindsItsRowFirst() = runTest(UnconfinedTestDispatcher()) {
        val f = base(); val c = ctl(f); c.start(); advanceUntilIdle()
        val e = (c.state.value.tree as Part.Ready).value.proposed.single()
        c.confirmRelation(e); advanceUntilIdle()
        assertEquals("POST" to "/v1/app/people/relations/3/confirm", f.sent.last().first to f.sent.last().second)
        assertEquals(PersonNotice.Saved, c.state.value.notice)
    }

    @Test fun aProposalWhoseRowIsGoneIsAFailureNotACall() = runTest(UnconfinedTestDispatcher()) {
        val f = base().apply { answers["/v1/app/people/relations"] = j("""{"relations":[]}""") }
        val c = ctl(f); c.start(); advanceUntilIdle()
        c.removeRelation((c.state.value.tree as Part.Ready).value.proposed.single()); advanceUntilIdle()
        assertTrue(f.sent.isEmpty())
        assertEquals(PersonNotice.Failed, c.state.value.notice)
    }

    @Test fun thisIsMeIsAPostAndItsClearIsADelete() = runTest(UnconfinedTestDispatcher()) {
        val f = base(); val c = ctl(f); c.start(); advanceUntilIdle()
        c.setSelf(true); advanceUntilIdle(); c.setSelf(false); advanceUntilIdle()
        assertEquals(listOf("POST", "DELETE"), f.sent.map { it.first })
        assertTrue(f.sent.all { it.second == "/v1/app/people/4/self" })
    }

    @Test fun aWriteOfflineSaysSoAndKeepsTheBusyFlagHonest() = runTest(UnconfinedTestDispatcher()) {
        val f = base(); val c = ctl(f); c.start(); advanceUntilIdle()
        f.offline = true
        c.setCommitment(1, "done"); advanceUntilIdle()
        assertEquals(PersonNotice.Offline, c.state.value.notice)
        assertFalse(c.state.value.busy)
    }

    private val dup = """{"contacts":[{"id":4,"name":"Dora Moretti","last_name":"Moretti"},{"id":8,"name":"Moretti Dora"},{"id":5,"name":"Gino"}]}"""

    @Test fun duplicatesAreOnlyTheGroupsThatIncludeThisPerson() = runTest(UnconfinedTestDispatcher()) {
        val f = base().apply { answers["/v1/app/contacts"] = j(dup); answers["/v1/app/caller/index"] = j("""{"entries":[]}""") }
        val c = ctl(f); c.start(); advanceUntilIdle()
        c.findDuplicates(); advanceUntilIdle()
        val d = (c.state.value.duplicates as Part.Ready).value
        assertEquals(1, d.size)
        assertEquals(setOf(4L, 8L), d[0].members.map { it.id }.toSet())
    }

    @Test fun aMergeAlwaysPreviewsFirstAndNeedsASecondTap() = runTest(UnconfinedTestDispatcher()) {
        val f = base().apply {
            answers["/v1/app/contacts"] = j(dup); answers["/v1/app/caller/index"] = j("""{"entries":[]}""")
            answers["POST /v1/app/people/merge"] = j("""{"dry_run":true,"merged":false,"winner_id":4,"loser_id":8,"moved":{"notes":2},"dropped":{}}""")
        }
        val c = ctl(f); c.start(); advanceUntilIdle()
        c.confirmMerge(); advanceUntilIdle()                                    // no preview yet: nothing is sent
        assertTrue(f.sent.isEmpty())
        c.findDuplicates(); advanceUntilIdle()
        val other = (c.state.value.duplicates as Part.Ready).value[0].members.first { it.id == 8L }
        c.previewMerge(other, keepThis = true); advanceUntilIdle()
        assertEquals(1, f.sent.size)
        assertEquals("""{"winner_id":4,"loser_id":8,"confirm":false}""", f.sent[0].third.toString())
        assertEquals(2, c.state.value.merge!!.preview!!.moved["notes"])
        f.answers["POST /v1/app/people/merge"] = j("""{"dry_run":false,"merged":true,"winner_id":4,"loser_id":8,"moved":{"notes":2},"dropped":{}}""")
        c.confirmMerge(); advanceUntilIdle()
        assertEquals("""{"winner_id":4,"loser_id":8,"confirm":true}""", f.sent[1].third.toString())
        assertTrue(c.state.value.merge!!.done)
        c.confirmMerge(); advanceUntilIdle()                                    // a second tap after done does nothing
        assertEquals(2, f.sent.size)
    }

    @Test fun aRefusedMergeIsShownAsRefusedAndNeverAsDone() = runTest(UnconfinedTestDispatcher()) {
        val f = base().apply { refuse["POST /v1/app/people/merge"] = 409 }
        val c = ctl(f); c.start(); advanceUntilIdle()
        c.previewMerge(PeopleDirectory.Person(8, "Moretti Dora"), keepThis = false); advanceUntilIdle()
        val m = c.state.value.merge!!
        assertTrue(m.refused); assertFalse(m.done); assertEquals(8L, m.winnerId); assertEquals(4L, m.loserId)
    }

    @Test fun theSearchReadsTheListWithTheQuery() = runTest(UnconfinedTestDispatcher()) {
        val f = Fake().apply { answers["/v1/app/contacts"] = j(dup) }
        val s = PeopleSearchController(f, backgroundScope, debounceMs = 0)
        s.start(); advanceUntilIdle()
        assertEquals(listOf("Dora Moretti", "Gino", "Moretti Dora"), (s.state.value.list as Part.Ready).value.map { it.name })
        s.setQuery("Dora"); advanceUntilIdle()
        assertEquals("/v1/app/contacts?limit=60&q=Dora", f.gets.last())
    }
}
