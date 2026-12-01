// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.voice.offline.VoicePacks
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertSame
import kotlin.test.assertTrue

class WakeWordSpecTest {

    @Test fun jarvisStaysTheDefaultAndEhiEriIsTheAlternative() {
        // misurato (SPEC §178): «Ehi ERI» si riconosce molto meno spesso
        assertSame(VoicePacks.JARVIS, VoicePacks.WAKE_WORD)
        assertEquals(listOf("jarvis", "ehi-eri"), VoicePacks.WAKE_WORDS.map { it.id })
        assertEquals("Ehi ERI", VoicePacks.EHI_ERI.label)
        assertEquals("Jarvis", VoicePacks.JARVIS.label)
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

    @Test fun ehiEriNeverListensForEriAlone() {
        // «▁E RI» da solo scatta su «eri», «Harry», «very»: ogni riga ha un saluto davanti
        VoicePacks.EHI_ERI.keywords.split('\n').forEach { l ->
            val tokens = l.substringBefore(" :").split(' ')
            assertTrue(tokens.size > 2, "riga troppo corta: «$l»")
        }
    }

    @Test fun unknownOrMissingChoiceFallsBackToTheDefault() {
        assertSame(VoicePacks.WAKE_WORD, VoicePacks.wakeWordById(null))
        assertSame(VoicePacks.WAKE_WORD, VoicePacks.wakeWordById("computer"))
        assertSame(VoicePacks.JARVIS, VoicePacks.wakeWordById("jarvis"))
    }

    @Test fun migrationKeepsJarvisForWhoAlreadyUsedIt() {
        // mai scelto, parola accesa: la usava con «Jarvis» e la tiene
        assertEquals("jarvis", VoicePacks.migrateWakeWordId(null, wakeWordEnabled = true))
        // mai scelto, parola spenta: parte dalla predefinita
        assertEquals(VoicePacks.WAKE_WORD.id, VoicePacks.migrateWakeWordId(null, wakeWordEnabled = false))
        // una scelta salvata vince sempre
        assertEquals("ehi-eri", VoicePacks.migrateWakeWordId("ehi-eri", wakeWordEnabled = true))
        assertEquals("jarvis", VoicePacks.migrateWakeWordId("jarvis", wakeWordEnabled = false))
        // salvata ma sconosciuta (versione futura tolta): la predefinita
        assertEquals(VoicePacks.WAKE_WORD.id, VoicePacks.migrateWakeWordId("computer", wakeWordEnabled = true))
    }

    @Test fun emptyBuildSettingsLeaveTheChoiceToTheSettings() {
        assertNull(VoicePacks.buildWakeWord("", ""))
        assertNull(VoicePacks.buildWakeWord("Computer", " ; "))
        assertSame(VoicePacks.WAKE_WORD, VoicePacks.wakeWord("", "", null))
        assertSame(VoicePacks.EHI_ERI, VoicePacks.wakeWord("", "", "ehi-eri"))
        assertSame(VoicePacks.JARVIS, VoicePacks.wakeWord("", "", "jarvis"))
    }

    @Test fun aLabelAloneOnlyRenamesWhatTheUiShows() {
        val w = VoicePacks.wakeWord("Computer", "", "jarvis")
        assertEquals("Computer", w.label)
        assertEquals(VoicePacks.JARVIS.keywords, w.keywords)
    }

    @Test fun buildKeywordsOverrideTheChoiceOneLinePerPhrase() {
        val w = VoicePacks.wakeWord("Ehi ERI", "▁HE Y ▁E RI :2.0 #0.25 @HEY_ERI; ▁E RI :1.5 #0.30 @ERI", "jarvis")
        assertEquals("build", w.id)
        assertEquals("Ehi ERI", w.label)
        assertEquals("▁HE Y ▁E RI :2.0 #0.25 @HEY_ERI\n▁E RI :1.5 #0.30 @ERI", w.keywords)
    }

    @Test fun buildKeywordsWithoutALabelShowERI() {
        assertEquals("ERI", VoicePacks.wakeWord("", "▁X", null).label)
    }
}
