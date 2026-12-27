// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.domain.AgeUnit
import io.github.enricof64.eri.phone.domain.CardAge
import io.github.enricof64.eri.phone.domain.CardAges
import io.github.enricof64.eri.phone.domain.PersonCards
import io.github.enricof64.eri.phone.domain.PhoneContact
import io.github.enricof64.eri.phone.domain.SelfContacts
import io.github.enricof64.eri.phone.domain.T9
import io.github.enricof64.eri.shared.model.CallerBirthday
import io.github.enricof64.eri.shared.model.CallerCommitment
import io.github.enricof64.eri.shared.model.CallerContact
import io.github.enricof64.eri.shared.model.CallerImportant
import io.github.enricof64.eri.shared.model.CallerIndexEntry
import io.github.enricof64.eri.shared.model.CallerLastContact
import io.github.enricof64.eri.shared.model.CallerRelation
import io.github.enricof64.eri.shared.model.CallerSummary
import io.github.enricof64.eri.shared.model.LastTalk
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The person card (roadmap C6): names, the lock rule, the last time, «You», the cache age. Invented people. */
class PersonCardTest {
    private val nova = CallerContact(
        id = "5", name = "Nova Example (Auntie)", firstName = "Nova", lastName = "Example", nickname = "Auntie",
        summary = CallerSummary(text = "Baker, old friend of the family."),
        lastContact = CallerLastContact(date = "2026-12-20", channel = "call", text = "talked about the oven. More words follow."),
        important = CallerImportant(
            birthday = CallerBirthday(monthDay = "03-14", inDays = 77, age = 42),
            relations = listOf(CallerRelation("uncle_aunt", "maternal")),
            commitments = listOf(CallerCommitment("lend the ladder", due = "2026-12-30", direction = "owed_by_me")),
            notes = listOf("allergic to nuts"),
        ),
    )

    @Test fun nicknameFirstWithTheRealNameBelowAndTheOtherWayRound() {
        val real = PersonCards.realName(nova)
        assertEquals("Nova Example", real)
        assertEquals("Auntie", PersonCards.names(real, "Auntie", true).main)
        assertEquals("Nova Example", PersonCards.names(real, "Auntie", true).sub)
        assertEquals("Nova Example", PersonCards.names(real, "Auntie", false).main)
        assertEquals("Auntie", PersonCards.names(real, "Auntie", false).sub)
        assertNull(PersonCards.names(real, null, true).sub)
        assertNull(PersonCards.names(real, "nova example", true).sub)
    }

    @Test fun anOlderServerNameWithTheNicknameInParenthesesIsCleaned() {
        assertEquals("Luna Example", PersonCards.realName(CallerContact(name = "Luna Example (Lu)")))
        assertEquals("Fallback", PersonCards.realName(CallerContact(name = ""), "Fallback"))
    }

    @Test fun unlockedShowsEverythingTheCardHas() {
        val v = PersonCards.view(nova, "Nova Example", true, unlocked = true)
        assertEquals("Baker, old friend of the family.", v.summary)
        assertEquals("2026-12-20", v.last?.date)
        assertEquals("call", v.last?.channel)
        assertEquals("talked about the oven", v.last?.text)
        assertEquals("03-14", v.birthdayMonthDay)
        assertEquals(77, v.birthdayInDays)
        assertEquals(listOf("uncle_aunt"), v.relations.map { it.code })
        assertEquals(listOf("lend the ladder"), v.commitments)
        assertEquals(listOf("allergic to nuts"), v.notes)
        assertFalse(v.withheld)
        assertTrue(v.hasImportant)
    }

    @Test fun lockedWithholdsEveryPrivateLineButKeepsTheNames() {
        val v = PersonCards.view(nova, "Nova Example", true, unlocked = false)
        assertEquals("Auntie", v.names.main)
        assertNull(v.summary)
        assertNull(v.last)
        assertNull(v.birthdayMonthDay)
        assertTrue(v.relations.isEmpty() && v.commitments.isEmpty() && v.notes.isEmpty())
        assertTrue(v.withheld)
        assertTrue(v.isEmpty)
    }

    @Test fun lockedWithNothingToHideDoesNotAskToUnlock() {
        val v = PersonCards.view(CallerContact(id = "9", name = "Luna Example"), "Luna Example", true, unlocked = false)
        assertFalse(v.withheld)
    }

    @Test fun theOwnersOwnCardIsJustYou() {
        val me = nova.copy(isSelf = true)
        val v = PersonCards.view(me, "Nova Example", true, unlocked = true)
        assertTrue(v.isSelf)
        assertNull(v.summary)
        assertNull(v.last)
        assertTrue(v.isEmpty)
        assertFalse(v.withheld)
    }

    @Test fun theLastTimeFallsBackToTheOlderLastTalk() {
        val old = CallerContact(id = "1", name = "Luna Example", lastTalk = LastTalk(source = "call", date = "2026-11-02", text = "Asked about the garden. Later."))
        val l = assertNotNull(PersonCards.last(old))
        assertEquals("2026-11-02", l.date)
        assertEquals("call", l.channel)
        assertEquals("Asked about the garden", l.text)
        assertNull(PersonCards.last(CallerContact(id = "2", name = "x")))
    }

    @Test fun aCountIsMarkedAsACountNotAsWords() {
        val c = CallerContact(id = "3", name = "x", lastContact = CallerLastContact("2026-12-25", "message", "×2 (↓1 ↑1)", counts = true))
        assertTrue(assertNotNull(PersonCards.last(c)).counts)
    }

    @Test fun cacheAgeWordsAndAClockThatWentBack() {
        val t = 1_000_000_000L
        assertEquals(CardAge(AgeUnit.NOW, 0), CardAges.of(t + 30_000, t))
        assertEquals(CardAge(AgeUnit.MINUTES, 5), CardAges.of(t + 5 * 60_000, t))
        assertEquals(CardAge(AgeUnit.HOURS, 3), CardAges.of(t + 3 * 3_600_000, t))
        assertEquals(CardAge(AgeUnit.DAYS, 2), CardAges.of(t + 2 * 86_400_000, t))
        assertEquals(CardAge(AgeUnit.NOW, 0), CardAges.of(t - 10_000, t))
    }

    @Test fun theOwnerIsLeftOutOfThePeopleToCall() {
        val keys = SelfContacts.keys(listOf(
            CallerIndexEntry("639980001", "+33639980001", "1", "Me Example", isSelf = true),
            CallerIndexEntry("639980002", "+33639980002", "2", "Luna Example"),
        ))
        assertEquals(setOf("639980001"), keys)
        val me = PhoneContact(1, "Me Example", listOf("06 39 98 00 01"))
        val luna = PhoneContact(2, "Luna Example", listOf("06 39 98 00 02"))
        val both = PhoneContact(3, "Two Numbers", listOf("06 39 98 00 03", "+33 6 39 98 00 01"))
        assertEquals(listOf(luna), SelfContacts.without(listOf(me, luna, both), keys))
        assertEquals(listOf(me, luna), SelfContacts.without(listOf(me, luna), emptySet()))
        assertTrue(SelfContacts.isSelf("+33 6 39 98 00 01", keys))
        assertFalse(SelfContacts.isSelf("12", keys))
    }

    @Test fun theNicknameFindsTheContactInTheDialerAndTheTextSearch() {
        val c = PhoneContact(1, "Nova Example", listOf("+1 555 012 3456"), nickname = "Auntie")
        val others = listOf(c, PhoneContact(2, "Luna Example", listOf("06 39 98 00 02")))
        assertEquals(listOf(1L), T9.search("28684", others).map { it.contact.id })       // «auntie» on the keypad
        assertEquals(listOf(1L), T9.search("6682", others).map { it.contact.id })        // the real name still works
        assertEquals(listOf(c), T9.textSearch("aunt", others))
        assertEquals(listOf(c), T9.textSearch("nova", others))
    }
}

class CardCacheTest {
    private val info = io.github.enricof64.eri.shared.model.CallerInfo(
        known = true,
        contact = io.github.enricof64.eri.shared.model.CallerContact(id = "5", name = "Nova Example", nickname = "Auntie",
            summary = CallerSummary(text = "Baker.")),
    )

    @Test fun aCardIsSavedEncryptedAndComesBackWithItsAge() {
        val store = io.github.enricof64.eri.shared.profile.InMemorySecretStorage()
        var t = 5_000L
        val cache = io.github.enricof64.eri.phone.domain.CardCache(store) { t }
        cache.put("p1", "639980001", info)
        val (back, at) = assertNotNull(cache.get("p1", "639980001"))
        assertEquals("Baker.", back.contact?.summary?.text)
        assertEquals(5_000L, at)
        assertEquals(1, store.map.size)                      // one blob, in the secret storage and nowhere else
        assertNull(cache.get("p2", "639980001"))             // another profile never reads it
        assertNull(cache.get(null, "639980001"))
    }

    @Test fun onlyTheNewestFortyAreKeptAndACardOfNobodyIsNotKept() {
        val store = io.github.enricof64.eri.shared.profile.InMemorySecretStorage()
        val cache = io.github.enricof64.eri.phone.domain.CardCache(store) { 1L }
        for (i in 0 until 45) cache.put("p", i.toString().padStart(9, '0'), info)
        assertNull(cache.get("p", "000000000"))
        assertNotNull(cache.get("p", "000000044"))
        cache.put("p", "999999999", io.github.enricof64.eri.shared.model.CallerInfo(known = false, contact = null))
        assertNull(cache.get("p", "999999999"))
    }

    @Test fun aBrokenBlobIsNoCache() {
        val store = io.github.enricof64.eri.shared.profile.InMemorySecretStorage()
        store.put(io.github.enricof64.eri.phone.domain.CardCache.SLOT, "not json")
        val cache = io.github.enricof64.eri.phone.domain.CardCache(store) { 1L }
        assertNull(cache.get("p", "639980001"))
        cache.put("p", "639980001", info)
        assertNotNull(cache.get("p", "639980001"))
    }
}
