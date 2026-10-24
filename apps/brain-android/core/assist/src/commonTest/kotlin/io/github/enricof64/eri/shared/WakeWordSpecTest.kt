package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.voice.offline.VoicePacks
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertSame

class WakeWordSpecTest {

    @Test fun emptyBuildSettingsKeepTheBundledWakeWord() {
        assertSame(VoicePacks.WAKE_WORD, VoicePacks.wakeWord("", ""))
        assertEquals(VoicePacks.WAKE_WORD.keywords, VoicePacks.wakeWord("  ", " ; ").keywords)
    }

    @Test fun aLabelAloneOnlyRenamesWhatTheUiShows() {
        val w = VoicePacks.wakeWord("Computer", "")
        assertEquals("Computer", w.label)
        assertEquals(VoicePacks.WAKE_WORD.keywords, w.keywords)
    }

    @Test fun keywordsAreOneLinePerPhrase() {
        val w = VoicePacks.wakeWord("Ehi ERI", "▁HE Y ▁E RI :2.0 #0.25 @HEY_ERI; ▁E RI :1.5 #0.30 @ERI")
        assertEquals("Ehi ERI", w.label)
        assertEquals("▁HE Y ▁E RI :2.0 #0.25 @HEY_ERI\n▁E RI :1.5 #0.30 @ERI", w.keywords)
    }

    @Test fun keywordsWithoutALabelKeepTheDefaultLabel() {
        assertEquals(VoicePacks.WAKE_WORD.label, VoicePacks.wakeWord("", "▁X").label)
    }
}
