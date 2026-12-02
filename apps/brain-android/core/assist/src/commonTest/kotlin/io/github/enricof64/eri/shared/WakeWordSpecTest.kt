// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.voice.offline.VoicePacks
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertSame
import kotlin.test.assertTrue

class WakeWordSpecTest {

    @Test fun eriIsTheDefaultAndEhiEriIsTheAlternative() {
        assertSame(VoicePacks.ERI, VoicePacks.WAKE_WORD)
        assertEquals(listOf("eri", "ehi-eri"), VoicePacks.WAKE_WORDS.map { it.id })
        assertEquals("Ehi ERI", VoicePacks.EHI_ERI.label)
        assertEquals("Hey ERI", VoicePacks.ERI.label)
    }

    @Test fun theKwsPackIsGenericAndHasNoWakeWordInItsId() {
        assertEquals("kws-wake-word", VoicePacks.KWS_WAKE_WORD.id)
        assertSame(VoicePacks.KWS_WAKE_WORD, VoicePacks.byId("kws-wake-word"))
    }

    @Test fun keywordLinesAreWellFormedSherpaKeywords() {
        // «▁TOK TOK … :spinta #soglia @NOME», token del bpe.model del modello KWS
        val line = Regex("""^▁\S+( \S+)* :\d+(\.\d+)? #0\.\d+ @[A-Z_]+$""")
        VoicePacks.WAKE_WORDS.forEach { w ->
            val lines = w.keywords.split('\n')
            assertTrue(lines.isNotEmpty())
            lines.forEach { assertTrue(line.matches(it), "riga KWS malformata in ${w.id}: «$it»") }
        }
    }

    @Test fun noWakeWordEverListensForEriAlone() {
        // «▁E RI» da solo scatta su «eri», «Harry», «very»: ogni riga ha un saluto davanti
        VoicePacks.WAKE_WORDS.flatMap { it.keywords.split('\n') }.forEach { l ->
            val tokens = l.substringBefore(" :").split(' ')
            assertTrue(tokens.size > 2, "riga troppo corta: «$l»")
        }
    }

    @Test fun unknownOrMissingChoiceFallsBackToTheDefault() {
        assertSame(VoicePacks.WAKE_WORD, VoicePacks.wakeWordById(null))
        assertSame(VoicePacks.WAKE_WORD, VoicePacks.wakeWordById("computer"))
        assertSame(VoicePacks.EHI_ERI, VoicePacks.wakeWordById("ehi-eri"))
    }

    @Test fun migrationKeepsKnownChoicesAndMapsAnythingElseToTheDefault() {
        // una scelta salvata e nota vince sempre
        assertEquals("ehi-eri", VoicePacks.migrateWakeWordId("ehi-eri"))
        assertEquals("eri", VoicePacks.migrateWakeWordId("eri"))
        // mai scelta: la predefinita
        assertEquals(VoicePacks.WAKE_WORD.id, VoicePacks.migrateWakeWordId(null))
        // salvata ma sconosciuta (parola ritirata o versione futura): la predefinita
        assertEquals("eri", VoicePacks.migrateWakeWordId("computer"))
    }

    @Test fun emptyBuildSettingsLeaveTheChoiceToTheSettings() {
        assertNull(VoicePacks.buildWakeWord("", ""))
        assertNull(VoicePacks.buildWakeWord("Computer", " ; "))
        assertSame(VoicePacks.WAKE_WORD, VoicePacks.wakeWord("", "", null))
        assertSame(VoicePacks.EHI_ERI, VoicePacks.wakeWord("", "", "ehi-eri"))
        assertSame(VoicePacks.ERI, VoicePacks.wakeWord("", "", "eri"))
    }

    @Test fun aLabelAloneOnlyRenamesWhatTheUiShows() {
        val w = VoicePacks.wakeWord("Computer", "", "eri")
        assertEquals("Computer", w.label)
        assertEquals(VoicePacks.ERI.keywords, w.keywords)
    }

    @Test fun buildKeywordsOverrideTheChoiceOneLinePerPhrase() {
        val w = VoicePacks.wakeWord("Ehi ERI", "▁HE Y ▁E RI :2.0 #0.25 @HEY_ERI; ▁E RI :1.5 #0.30 @ERI", "eri")
        assertEquals("build", w.id)
        assertEquals("Ehi ERI", w.label)
        assertEquals("▁HE Y ▁E RI :2.0 #0.25 @HEY_ERI\n▁E RI :1.5 #0.30 @ERI", w.keywords)
    }

    @Test fun buildKeywordsWithoutALabelShowERI() {
        assertEquals("ERI", VoicePacks.wakeWord("", "▁X", null).label)
    }
}
