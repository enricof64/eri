// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.model.AssistantNames
import io.github.enricof64.eri.shared.model.AssistantNames.Problem
import io.github.enricof64.eri.shared.model.Me
import io.github.enricof64.eri.shared.model.BrainJson
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

// The per-person assistant name (fictional names only).
class AssistantNamesTest {
    @Test fun isolateWrapsInFirstStrongIsolates() {
        assertEquals("⁨Nova⁩", AssistantNames.isolate("  Nova "))
        assertEquals("", AssistantNames.isolate("   "))
        // a name that already carries isolates cannot unbalance the pair
        assertEquals("⁨Nova⁩", AssistantNames.isolate("⁨Nova⁩"))
    }

    @Test fun aServerNameIsCachedOnlyWhenTheClientWouldAcceptIt() {
        assertEquals("Nova", AssistantNames.acceptFromServer("  Nova "))
        assertNull(AssistantNames.acceptFromServer(null))
        assertNull(AssistantNames.acceptFromServer("   "))
        assertNull(AssistantNames.acceptFromServer("N".repeat(AssistantNames.MAX_LEN + 1)))
        assertEquals("N".repeat(AssistantNames.MAX_LEN), AssistantNames.acceptFromServer("N".repeat(AssistantNames.MAX_LEN)))
        assertNull(AssistantNames.acceptFromServer("a<b>"))
    }

    @Test fun resolveOrder() {
        assertEquals("Nova", AssistantNames.resolve(" Nova ", "Luna", "ERI"))
        assertEquals("Luna", AssistantNames.resolve(null, "Luna", "ERI"))
        assertEquals("ERI", AssistantNames.resolve("  ", null, "ERI"))
    }

    @Test fun precheckMirrorsTheServerRules() {
        assertNull(AssistantNames.precheck("Nova"))
        assertNull(AssistantNames.precheck("Mary-Jane O'Hara"))
        assertNull(AssistantNames.precheck("Élodie"))
        assertNull(AssistantNames.precheck("Luna 2"))
        assertEquals(Problem.EMPTY, AssistantNames.precheck("   "))
        assertEquals(Problem.NO_LETTER, AssistantNames.precheck("1234"))
        assertEquals(Problem.TOO_LONG, AssistantNames.precheck("a".repeat(25)))
        assertNull(AssistantNames.precheck("a".repeat(24)))
        for (bad in listOf("<b>", "a{b}", "a\nb", "«x»", "a‮b", "a\"b", "a`b")) assertEquals(Problem.BAD_CHAR, AssistantNames.precheck(bad), bad)
    }

    @Test fun meCarriesTheSource() {
        val me = BrainJson.decodeFromString(Me.serializer(), """{"user_id":"alice","assistant_name":"Nova","assistant_name_source":"user"}""")
        assertEquals(AssistantNames.Source.USER, me.assistantNameSource)
        assertNull(BrainJson.decodeFromString(Me.serializer(), """{"user_id":"alice"}""").assistantNameSource)
    }
}
