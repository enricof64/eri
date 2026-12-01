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
}
