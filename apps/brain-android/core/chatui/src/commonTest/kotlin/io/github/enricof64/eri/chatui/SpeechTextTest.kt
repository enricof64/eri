// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui

import kotlin.test.Test
import kotlin.test.assertEquals

class SpeechTextTest {
    @Test fun dropsCodeBlocksAndMarks() =
        assertEquals("Titolo Ecco il risultato", SpeechText.plain("# Titolo\n```kotlin\nval x = 1\n```\n**Ecco** il risultato"))

    @Test fun keepsLinkTextNotTarget() =
        assertEquals("see the docs now", SpeechText.plain("see [the docs](https://example.com/a_b) now"))

    @Test fun onlyCodeIsEmpty() = assertEquals("", SpeechText.plain("```\nx\n```"))

    private val answer = listOf(
        "## Plan",
        "The loan costs **~512 €/mese** [1] and about 180k in total [2][3].",
        "",
        "| Year | Cost | Gain |",
        "|------|------|------|",
        "| 2027 | 5k | 2k |",
        "",
        "1. Compare offers [1, 2]",
        "2. See [the docs](https://example.com/a) [S3]",
        "Keep [sic] and [2024] as they are.",
    ).joinToString("\n")

    @Test fun citationsAreNeverSpoken() {
        assertEquals("It works. Next.", SpeechText.plain("It works [1]. Next [2][3]."))
        assertEquals("a b c d", SpeechText.plain("a [1] b [1, 2] c [S3] d [1-3]"))
        assertEquals("a b", SpeechText.plain("a [1](https://example.com) b"))
    }

    @Test fun legitimateBracketsStay() {
        assertEquals("He wrote [sic] in [2024] and [see note].", SpeechText.plain("He wrote [sic] in [2024] and [see note]."))
    }

    @Test fun serverTextKeepsLinesAndPipesButNotCitationsOrMarks() {
        assertEquals(
            "Plan\nThe loan costs ~512 €/mese and about 180k in total.\n\n| Year | Cost | Gain |\n|------|------|------|\n| 2027 | 5k | 2k |\n\n" +
                "1. Compare offers\n2. See the docs\nKeep [sic] and [2024] as they are.",
            SpeechText.forServer(answer),
        )
    }

    @Test fun localTextTurnsTableRowsIntoSentences() {
        assertEquals(
            "Plan The loan costs ~512 €/mese and about 180k in total. Year: Cost, Gain. 2027: 5k, 2k. " +
                "1. Compare offers 2. See the docs Keep [sic] and [2024] as they are.",
            SpeechText.plain(answer),
        )
    }
}
