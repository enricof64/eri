// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chatui.SpeechText
import kotlin.test.Test
import kotlin.test.assertEquals

/** What Android reads aloud is the shared [SpeechText]; it must say what the old Android-only rule said. */
class SpeechTextTest {
    /** The rule `ReadAloud.plainForSpeech` had before it moved (kept here as the reference). */
    private fun old(md: String): String = md
        .replace(Regex("```[\\s\\S]*?```"), " ")
        .replace(Regex("[*_`#>|]+"), " ")
        .replace(Regex("\\[([^\\]]+)]\\([^)]*\\)"), "$1")
        .replace(Regex("\\s+"), " ")
        .trim()

    private val samples = listOf(
        "Hello **world**, this is _fine_.",
        "# Title\n\nSome text with a [link](https://example.com/a_b) and more.",
        "Code:\n```kotlin\nval x = 1\n```\nDone.",
        "> quote | table | row",
        "[**bold link**](https://x.y/z) then `inline` code",
        "plain text with   spaces\n\nand lines",
        "Una risposta in italiano: «ciao» - elenco:\n* uno\n* due",
        "",
    )

    @Test fun sameWordsAsBefore() {
        for (s in samples) assertEquals(old(s), SpeechText.plain(s), s)
    }
}
