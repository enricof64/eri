// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes

import io.github.enricof64.eri.notes.eri.AskEri
import kotlin.test.Test
import kotlin.test.assertTrue

class AskEriDraftTest {
    @Test fun askEriDraftCarriesTheNoteAndIsCapped() {
        val d = AskEri.draft("Plan", "Plan\nsteps", "About my note «%1\$s»:", "[cut]")
        assertTrue(d.startsWith("About my note «Plan»:\n\nPlan\nsteps"))
        val long = AskEri.draft("L", "x".repeat(AskEri.MAX_CHARS + 50), "%1\$s", "[cut]")
        assertTrue(long.contains("[cut]"))
        assertTrue(long.length < AskEri.MAX_CHARS + 50)
    }
}
