// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.ui.ChatColorPresets
import io.github.enricof64.eri.messaggi.ui.contrastRatio
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** SPEC §411: stable tone per room id, unique ids, WCAG AA (4.5:1) for every tone in light and dark. */
class ChatColorsTest {
    @Test fun sameRoomAlwaysGetsTheSameTone() {
        val id = "!abc123:example.org"
        assertEquals(ChatColorPresets.PASTEL.toneFor(id), ChatColorPresets.PASTEL.toneFor(id))
        // Pinned value: changing the hash or the tone order would recolour every chat.
        assertEquals(Math.floorMod(id.hashCode(), ChatColorPresets.PASTEL.tones.size), ChatColorPresets.PASTEL.tones.indexOf(ChatColorPresets.PASTEL.toneFor(id)))
    }

    @Test fun roomsSpreadAcrossTones() {
        val used = (1..200).map { ChatColorPresets.PASTEL.toneFor("!room$it:example.org") }.toSet()
        assertEquals(ChatColorPresets.PASTEL.tones.size, used.size)
    }

    @Test fun minimalHasNoToneAndIdsAreUnique() {
        assertNull(ChatColorPresets.MINIMAL.toneFor("!x:y"))
        assertEquals(ChatColorPresets.all.size, ChatColorPresets.all.map { it.id }.toSet().size)
        assertEquals(ChatColorPresets.DEFAULT, ChatColorPresets.byId("unknown"))
    }

    @Test fun everyToneMeetsWcagAaInLightAndDark() {
        for (preset in ChatColorPresets.all) for (t in preset.tones) {
            assertTrue(contrastRatio(t.bgLight, t.fgLight) >= 4.5, "${preset.id} light ${contrastRatio(t.bgLight, t.fgLight)}")
            assertTrue(contrastRatio(t.bgDark, t.fgDark) >= 4.5, "${preset.id} dark ${contrastRatio(t.bgDark, t.fgDark)}")
        }
    }
}
