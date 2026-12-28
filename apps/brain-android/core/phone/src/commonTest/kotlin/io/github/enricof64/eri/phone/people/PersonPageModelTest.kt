// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.people

import io.github.enricof64.eri.phone.domain.PersonCards
import kotlinx.serialization.json.Json
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The person page's pure part. Invented people (Ada, Bruno, Dora...), the shapes of the server's answers. */
class PersonPageModelTest {
    private fun j(s: String) = Json.parseToJsonElement(s)

    private val tree = j("""{"person_id":4,"is_me":false,"relations":[
        {"person_id":1,"name":"Ada","is":"grandchild","of":4,"side":null,"source":"manual","scope":"mine"},
        {"person_id":5,"name":"Gino","is":"partner","of":4,"side":null,"source":"manual","scope":"others"},
        {"person_id":6,"name":"Elia","is":"colleague","of":4,"side":null,"source":"manual","scope":"others"},
        {"person_id":2,"name":"Bruno","is":"child","of":4,"side":null,"source":"proposed","scope":"others"}],
        "among_others":[{"id":8,"person_id":5,"other_id":1,"type":"friend","person_name":"Gino","other_name":"Ada","source":"manual"},
                        {"id":9,"person_id":6,"other_id":1,"type":"other","person_name":"Elia","other_name":"Ada","source":"proposed"}]}""")

    @Test fun theTreeGroupsFamilyThenOthersAndKeepsProposalsApart() {
        val t = PersonPage.tree(tree)
        assertEquals(listOf("Gino", "Ada"), t.family.map { it.name })          // partner comes before grandchild in the picker order
        assertEquals(listOf("Elia"), t.others.map { it.name })
        assertEquals(listOf("Bruno"), t.proposed.map { it.name })
        assertEquals(1, t.around.size)                                          // the proposal between others is not shown as a fact
        assertFalse(t.empty)
    }

    @Test fun anEmptyOrBrokenTreeIsEmptyNotACrash() {
        assertTrue(PersonPage.tree(j("""{"relations":[],"among_others":[]}""")).empty)
        assertTrue(PersonPage.tree(null).empty)
        assertTrue(PersonPage.tree(j("""[1,2]""")).empty)
    }

    @Test fun aRelationIdIsFoundEitherWayRound() {
        val rows = PersonPage.relationRows(j("""{"relations":[{"id":3,"person_id":2,"other_id":4,"type":"parent"},{"id":7,"person_id":4,"other_id":9,"type":"friend"}]}"""))
        // «2 is parent of 4» is also «4 is child of 2»
        assertEquals(3, PersonPage.findRelationId(rows, 2, "parent", 4))
        assertEquals(3, PersonPage.findRelationId(rows, 4, "child", 2))
        assertEquals(7, PersonPage.findRelationId(rows, 9, "friend", 4))
        assertNull(PersonPage.findRelationId(rows, 9, "colleague", 4))
    }

    @Test fun aRelationBodyReadsOtherIsTypeOfSelfAndIsRefusedWhenWrong() {
        val b = assertNotNull(PersonPage.relationBody(4, 1, "grandparent", "maternal"))
        assertEquals("""{"person_id":1,"other_id":4,"type":"grandparent","side":"maternal"}""", b.toString())
        assertEquals("""{"person_id":1,"other_id":4,"type":"friend"}""", PersonPage.relationBody(4, 1, "friend", "maternal").toString())   // a side only where it fits
        assertNull(PersonPage.relationBody(4, 4, "friend", null))
        assertNull(PersonPage.relationBody(4, 1, "boss", null))
        assertNull(PersonPage.relationBody(4, 0, "friend", null))
    }

    private val ix = j("""{"person_id":4,"interactions":[
        {"id":1,"summary":"Sunday call.","description":"","date":"2026-12-20","kind":"call","source":"call_note"},
        {"id":2,"summary":"×12 (↓8 ↑4)","description":"Photos of the garden.","date":"2026-11-02","kind":"message","source":"messaging"},
        {"id":3,"summary":"Transcript","description":"raw words that must not show","date":"2026-11-30","kind":"call","source":"call_transcript"},
        {"id":4,"summary":"Lunch","description":"","date":"2026-11-30","kind":"meeting","source":"manual"}]}""")

    @Test fun theTimelineIsNewestFirstByMonthAndShowsNoRawTranscript() {
        val m = PersonPage.timeline(PersonPage.interactions(ix))
        assertEquals(listOf("2026-12", "2026-11"), m.map { it.month })
        assertEquals(listOf(4L, 3L, 2L), m[1].entries.map { it.id })            // same day: higher id first
        val tr = m[1].entries.first { it.id == 3L }
        assertEquals("", tr.text)                                               // a transcript row shows no body
        val msg = m[1].entries.first { it.id == 2L }
        assertEquals(PersonPage.Counts(12, 8, 4), msg.counts)
        assertEquals("", msg.title)
        assertEquals("Photos of the garden.", msg.text)
        assertTrue(msg.editable)
        assertFalse(m[0].entries.single().editable)
        assertEquals(listOf(1L), PersonPage.timeline(PersonPage.interactions(ix), "call").flatMap { it.entries }.filter { it.date.startsWith("2026-12") }.map { it.id })
    }

    @Test fun commitmentsAreSplitByWhatThePersonHasToDo() {
        val rows = PersonPage.commitmentRows(j("""{"commitments":[
            {"id":1,"text":"Write the recipe","direction":"owed_by_me","due":"2026-12-30","status":"open","source":"manual"},
            {"id":2,"text":"Send the photos","direction":"owed_by_me","due":"2026-12-20","status":"open","source":"manual"},
            {"id":3,"text":"Lend the machine","direction":"owed_to_me","due":"2027-02-01","status":"open","source":"manual"},
            {"id":4,"text":"Name the guesthouse","direction":"owed_by_me","due":"2026-12-29","status":"proposed","source":"agent"},
            {"id":5,"text":"Return the ladder","direction":"owed_by_me","due":null,"status":"done","source":"manual"}]}"""))
        val c = PersonPage.commitments(rows, "2026-12-28")
        assertEquals(listOf(2L, 1L), c.mine.map { it.id })                      // by due date
        assertEquals(PersonPage.DueState.OVERDUE, c.mine[0].dueState)
        assertEquals(PersonPage.DueState.SOON, c.mine[1].dueState)      // two days away is «soon»
        assertEquals(listOf(3L), c.theirs.map { it.id })
        assertEquals(PersonPage.DueState.LATER, c.theirs[0].dueState)
        assertEquals(listOf(4L), c.proposed.map { it.id })
        assertEquals(PersonPage.DueState.NONE, c.proposed[0].dueState)       // only an open one is late or soon
        assertEquals(listOf(5L), c.closed.map { it.id })
        assertFalse(c.isEmpty)
        assertTrue(PersonPage.commitments(emptyList(), "2026-12-28").isEmpty)
    }

    @Test fun aCommitmentBodyNeedsATextAndAValidDate() {
        assertNull(PersonPage.commitmentBody("  ", "owed_by_me", null))
        assertEquals("""{"text":"Call back","direction":"owed_to_me","status":"open","due":"2027-01-05"}""", PersonPage.commitmentBody(" Call back ", "owed_to_me", "2027-01-05").toString())
        assertEquals("""{"text":"x","direction":"owed_by_me","status":"open"}""", PersonPage.commitmentBody("x", "weird", "not-a-date").toString())
    }

    @Test fun theHeatmapAndThePhotosAreCountsAndDatesOnly() {
        val h = PersonPage.heat(j("""{"year":2026,"days":[{"day":"2026-12-20","counts":{"call":1,"mail":2},"level":3},{"day":"bad"}],
            "summary":{"longest_streak":4,"days_with_contact":9,"total":15}}"""), 2025)
        assertEquals(2026, h.year)
        assertEquals(1, h.days.size)
        assertEquals(mapOf("call" to 1, "mail" to 2), h.days[0].counts)
        assertEquals(PersonPage.HeatSummary(4, 9, 15), h.summary)
        val p = PersonPage.photos(j("""{"linked":true,"more":true,"assets":[{"id":"a1","taken_at":"2026-12-01T10:00:00Z"},{"id":"a2","taken_at":"2026-12-01T12:00:00Z"},{"id":"a3","taken_at":"2026-10-03T09:00:00Z"}]}"""))
        assertEquals(PersonPage.Photos(true, true, listOf("2026-12-01", "2026-10-03")), p)
        assertFalse(PersonPage.photos(j("""{"linked":false,"assets":[]}""")).linked)
    }

    @Test fun aMergePreviewReadsWhatWouldMoveAndDrop() {
        val r = assertNotNull(PersonPage.mergeReport(j("""{"dry_run":true,"merged":false,"winner_id":4,"loser_id":8,
            "moved":{"notes":2,"interactions":5,"relations":0},"dropped":{"aliases":1},"undo":{"supported":false}}""")))
        assertTrue(r.dryRun); assertFalse(r.merged)
        assertEquals(5, r.moved["interactions"]); assertEquals(1, r.dropped["aliases"])
        assertNull(PersonPage.mergeReport(j("""{"nothing":1}""")))
        assertEquals("""{"winner_id":4,"loser_id":8,"confirm":false}""", PersonPage.mergeBody(4, 8, false).toString())
    }

    private val card = j("""{"person_id":4,"is_self":false,"first_name":"Dora","last_name":"Moretti","nickname":"Nonna","name":"Dora Moretti",
        "summary":{"text":"Calls on Sundays.","pinned":false,"generated_at":"2026-12-01","stale":true},
        "last":{"date":"2026-12-20","kind":"call","source":"call_note","text":"Sunday call.","counts":false},
        "important":{"birthday":{"month_day":"01-09","in_days":12,"age":75},"relations":[{"code":"grandparent","side":"maternal"}],
          "commitments":[{"text":"Write the recipe","due":"2026-12-30","direction":"owed_by_me"}],"notes":["Allergic to cats."]}}""")

    @Test fun theCardIsTheSameOneTheCallScreenDraws() {
        val c = PersonPage.card(card, 4)
        val v = PersonCards.view(c, "", nicknameFirst = true, unlocked = true)
        assertEquals("Nonna", v.names.main); assertEquals("Dora Moretti", v.names.sub)
        assertEquals("Calls on Sundays.", v.summary)
        assertEquals("call", v.last?.channel); assertEquals("01-09", v.birthdayMonthDay)
        assertEquals(listOf("grandparent"), v.relations.map { it.code })
        assertEquals(listOf("Allergic to cats"), v.notes)       // the card shortens a note to its first sentence
    }

    @Test fun aLockedPhoneWithholdsTheSummaryAndTheNotes() {
        val v = PersonCards.view(PersonPage.card(card, 4), "", nicknameFirst = true, unlocked = false)
        assertNull(v.summary); assertNull(v.last); assertTrue(v.notes.isEmpty()); assertTrue(v.withheld)
        assertEquals("Nonna", v.names.main)
    }

    @Test fun theOwnersCardCarriesNamesOnly() {
        val me = PersonPage.card(j("""{"person_id":1,"is_self":true,"first_name":"Ada","last_name":"Lindqvist","summary":null,"last":null,"important":{"birthday":null,"relations":[],"commitments":[],"notes":[]}}"""), 1)
        assertTrue(me.isSelf)
        assertTrue(PersonCards.view(me, "", true, unlocked = true).isEmpty)
    }

    @Test fun anAnswerOfAnotherShapeIsAnEmptyCardNotACrash() {
        assertEquals("9", PersonPage.card(null, 9).id)
        assertEquals("9", PersonPage.card(j("""[1]"""), 9).id)
    }

    @Test fun theSummaryKnowsWhoWroteIt() {
        val s = PersonPage.summary(j("""{"person_id":4,"text":" Mine. ","pinned":true,"origin":"owner","generated_at":null}"""))
        assertEquals("Mine.", s.text); assertTrue(s.pinned); assertFalse(s.machine)
        val m = PersonPage.summary(j("""{"text":"Guess.","pinned":false,"origin":"machine"}"""))
        assertTrue(m.machine)
        assertNull(PersonPage.summary(j("""{"text":null,"pinned":false}""")).text)
    }

    @Test fun pathsAreBuiltSafely() {
        assertEquals("/v1/app/people/4/heatmap?year=2026&kind=call,mail", PeoplePaths.heatmap(4, 2026, setOf("mail", "call")))
        assertEquals("/v1/app/people/4/heatmap?year=2026", PeoplePaths.heatmap(4, 2026))
        assertEquals("/v1/app/contacts?limit=60&q=Dora%20M%26", PeoplePaths.contacts(" Dora M& ", 60))
        assertEquals("/v1/app/contacts?limit=100", PeoplePaths.contacts(" ", 100))
    }
}
