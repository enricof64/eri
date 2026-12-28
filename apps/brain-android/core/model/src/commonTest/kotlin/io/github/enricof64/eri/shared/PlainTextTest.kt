// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.text.PlainText
import kotlin.test.Test
import kotlin.test.assertEquals

class PlainTextTest {
    @Test fun boldAndListMarkersAreStripped() {
        val md = "Nova Dept: **Region A (stats)**\n- **November 2026**: 2.1%\n- **October**: 2.0%"
        assertEquals("Nova Dept: Region A (stats) November 2026: 2.1% October: 2.0%", PlainText.fromMarkdown(md))
    }

    @Test fun headingsLinksAndCodeKeepTheirWords() {
        val md = "# Title\n> quote\n1. one [site](https://example.org/x) and `code` ![alt](https://example.org/i.png)"
        assertEquals("Title quote one site and code alt", PlainText.fromMarkdown(md))
    }

    @Test fun plainTextIsUntouched() {
        assertEquals("Hello world", PlainText.fromMarkdown("Hello   world"))
        assertEquals("", PlainText.fromMarkdown(""))
    }
}
