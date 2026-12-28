// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.people

import kotlinx.serialization.json.Json
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** The search and the duplicate finder (a port of the web page's `duplicates.js`). Invented people. */
class PeopleDirectoryTest {
    private fun p(id: Long, name: String, nick: String? = null, last: String? = null, job: String? = null) =
        PeopleDirectory.Person(id, name, lastName = last, nickname = nick, job = job)

    private val dora = p(4, "Dora Moretti", last = "Moretti", job = "Retired teacher")
    private val doraSwapped = p(8, "Moretti Dora")
    private val nonna = p(9, "Nonna")
    private val doraNick = p(10, "Dora Moretti (Nonna)", nick = "Nonna", last = "Moretti")
    private val gino = p(5, "Gino Ferrante")
    private val ginoPhone = p(6, "G. Ferrante")

    @Test fun theSameNameInAnyOrderAccentsAndCaseIsADuplicate() {
        val g = PeopleDirectory.duplicates(listOf(dora, doraSwapped, p(1, "Ada Lindqvist"), p(2, "ÀDA lindqvist")))
        assertEquals(2, g.size)
        assertTrue(g.all { it.reasons == listOf(PeopleDirectory.Reason.SAME_NAME) })
        assertEquals(setOf(4L, 8L, 1L, 2L), PeopleDirectory.duplicateIds(g))
    }

    @Test fun twoCardsWithOneNumberAreADuplicateWhateverTheirNames() {
        val g = PeopleDirectory.duplicates(listOf(gino, ginoPhone, dora), listOf(5L to "123456789", 6L to "123456789", 4L to "987654321"))
        assertEquals(1, g.size)
        assertEquals(listOf(PeopleDirectory.Reason.SAME_PHONE), g[0].reasons)
        assertEquals(setOf(5L, 6L), g[0].members.map { it.id }.toSet())
    }

    @Test fun aOneWordCardNamedLikeANicknameIsADuplicate() {
        val g = PeopleDirectory.duplicates(listOf(nonna, doraNick, gino))
        assertEquals(1, g.size)
        assertEquals(listOf(PeopleDirectory.Reason.NICKNAME_NAME), g[0].reasons)
    }

    @Test fun theRichestCardIsTheDefaultSurvivorAndStrongestReasonsComeFirst() {
        val g = PeopleDirectory.duplicates(listOf(doraSwapped, dora, gino, ginoPhone), listOf(5L to "123456789", 6L to "123456789"))
        assertEquals(PeopleDirectory.Reason.SAME_PHONE, g[0].reasons.first())
        val names = g.first { it.members.any { m -> m.id == 4L } }.members
        assertEquals(4L, names.first().id)                                      // last name and job: says more
    }

    @Test fun nobodyIsAlone() {
        assertTrue(PeopleDirectory.duplicates(listOf(dora, gino)).isEmpty())
        assertTrue(PeopleDirectory.duplicates(emptyList()).isEmpty())
    }

    @Test fun searchIgnoresAccentsAndCaseAndWantsEveryWord() {
        val list = listOf(dora, gino, p(7, "José Núñez", job = "Baker"))
        assertEquals(listOf(7L), PeopleDirectory.filter(list, "jose NUNEZ").map { it.id })
        assertEquals(listOf(4L), PeopleDirectory.filter(list, "dora teacher").map { it.id })
        assertEquals(3, PeopleDirectory.filter(list, "  ").size)
        assertTrue(PeopleDirectory.filter(list, "zzz").isEmpty())
    }

    @Test fun theListAndTheNumberIndexAreReadLeniently() {
        val people = PeopleDirectory.people(Json.parseToJsonElement("""{"contacts":[{"id":"12","complete_name":"Dora Moretti (Nonna)","first_name":"Dora","last_name":"Moretti"},{"id":13,"name":"Gino"},{"nope":1}]}"""))
        assertEquals(listOf(12L, 13L), people.map { it.id })
        assertEquals("Dora Moretti (Nonna)", people[0].name)
        assertEquals(1, PeopleDirectory.people(Json.parseToJsonElement("""[{"id":5,"name":"A"}]""")).size)
        val keys = PeopleDirectory.phoneKeys(Json.parseToJsonElement("""{"entries":[{"key":"123456789","contact_id":"12"},{"key":"12","contact_id":3},{"key":"555123456"}]}"""))
        assertEquals(listOf(12L to "123456789"), keys)                          // a short key and a key without a contact are dropped
    }
}
