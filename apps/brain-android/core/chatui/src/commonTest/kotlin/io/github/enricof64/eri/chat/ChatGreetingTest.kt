// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import io.github.enricof64.eri.chat.ui.greetingRes
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.ui.components.Greeting
import io.github.enricof64.eri.ui.theme.TimeOfDay
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The empty chat greets like Oggi: «Buonasera,\nAlice», the name in the time-of-day gradient. */
class ChatGreetingTest {
    private val brush = Brush.linearGradient(listOf(Color.Red, Color.Blue))

    @Test fun theFirstNameIsTheFirstWordOfTheDisplayName() {
        assertEquals("Alice", Greeting.firstName("Alice Rossi"))
        assertEquals("Alice", Greeting.firstName("  Alice  "))
        assertNull(Greeting.firstName(null))
        assertNull(Greeting.firstName("   "))
    }

    @Test fun theNameGoesOnItsOwnLineInTheGradient() {
        val t = Greeting.text("Buonasera", "Alice", brush)
        assertEquals("Buonasera,\nAlice", t.text)
        val span = t.spanStyles.single()
        assertEquals("Alice", t.text.substring(span.start, span.end))
        assertEquals(brush, span.item.brush)
    }

    @Test fun withoutANameTheGreetingStandsAlone() {
        val t = Greeting.text("Buongiorno", null, brush)
        assertEquals("Buongiorno", t.text)
        assertTrue(t.spanStyles.isEmpty())
    }

    @Test fun everyTimeOfDayHasItsOwnTranslatedGreeting() {
        assertEquals(Res.string.greeting_morning, greetingRes(TimeOfDay.MATTINA))
        assertEquals(Res.string.greeting_afternoon, greetingRes(TimeOfDay.POMERIGGIO))
        assertEquals(Res.string.greeting_evening, greetingRes(TimeOfDay.SERA))
        assertEquals(Res.string.greeting_night, greetingRes(TimeOfDay.NOTTE))
    }
}
