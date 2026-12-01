// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.domain.PhoneContact
import io.github.enricof64.eri.phone.domain.T9
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

class T9Test {
    private val mario = PhoneContact(1, "Mario Rossi", listOf("+1 555 012 3456"))
    private val maria = PhoneContact(2, "Maria Rinaldi", listOf("06 39 98 00 01"))
    private val elodie = PhoneContact(3, "Élodie Ça", listOf("+33 6 39 98 00 02"))
    private val all = listOf(mario, maria, elodie)

    @Test fun keysFoldAccents() {
        assertEquals('3', T9.key('É'))
        assertEquals('2', T9.key('ç'))
        assertEquals('7', T9.key('s'))
        assertNull(T9.key('-'))
        assertEquals("PQRS", T9.letters('7').uppercase())
    }

    @Test fun wordPrefixWinsAndHighlights() {
        val h = T9.match("6274", maria)!!   // «mari»
        assertEquals(0 until 4, h.nameRange)
        val r = T9.match("7677", mario)!!   // «ross», second word
        assertEquals(6 until 10, r.nameRange)
        assertTrue(T9.match("6274", maria)!!.score > r.score)
    }

    @Test fun acrossWordsAndInitials() {
        // «mariar» = Maria R…
        val j = T9.match("627427", maria)!!
        assertEquals(800, j.score)
        assertEquals(0 until 7, j.nameRange)
        // initials M R = 6 7
        assertEquals(600, T9.match("67", mario)!!.score)
    }

    @Test fun accentedNamesMatch() {
        assertEquals(0 until 6, T9.match("356343", elodie)!!.nameRange) // «elodie»
    }

    @Test fun digitsMatchInsideNumbers() {
        val h = T9.match("1234", mario)!!
        assertEquals(200, h.score)
        assertEquals("+1 555 012 3456", h.number)
        assertEquals(5 until 9, h.numberRange)
        assertEquals(400, T9.match("0639", maria)!!.score)
    }

    @Test fun singleDigitDoesNotListEveryone() {
        // «2» is a word start only in Élodie «Ça»: she comes first; the others only through a digit of their number
        val r = T9.search("2", all)
        assertEquals(elodie, r.first().contact)
        assertTrue(r.drop(1).all { it.nameRange == null && it.number != null })
    }

    @Test fun searchOrdersByScoreThenName() {
        val r = T9.search("627", all).map { it.contact.name }
        assertEquals(listOf("Maria Rinaldi", "Mario Rossi"), r)
    }

    @Test fun textSearchByWordPrefixAndDigits() {
        assertEquals(listOf(mario), T9.textSearch("ros", all))
        assertEquals(listOf(elodie), T9.textSearch("elo", all))
        assertEquals(listOf(maria), T9.textSearch("0001", all))
        assertEquals(all, T9.textSearch("  ", all))
    }
}
