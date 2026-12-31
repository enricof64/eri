// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.ui.ChatColorPresets
import io.github.enricof64.eri.messaggi.ui.contrastRatio
import io.github.enricof64.eri.messaggi.ui.metaColor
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

    @Test fun bubbleMetaTextMeetsAaOnEveryToneAndOnTheThemeBubbles() {
        // time / edited / read markers use a solid colour, never fg at 60 % alpha (3.1:1 to 4.2:1 on some presets)
        for (preset in ChatColorPresets.all) for (t in preset.tones) {
            assertTrue(contrastRatio(metaColor(t.bgLight, t.fgLight), t.bgLight) >= 4.5, "${preset.id} light meta")
            assertTrue(contrastRatio(metaColor(t.bgDark, t.fgDark), t.bgDark) >= 4.5, "${preset.id} dark meta")
        }
        // received bubbles (s1 / t1) and the minimal sent bubble (t1 / bg), both themes
        val themes = listOf(0xFFFFFFFFL to 0xFF141518L, 0xFF131417L to 0xFFEEEEF0L)
        for ((bg, fg) in themes) {
            assertTrue(contrastRatio(metaColor(bg, fg), bg) >= 4.5, "received meta")
            assertTrue(contrastRatio(metaColor(fg, bg), fg) >= 4.5, "minimal meta")
        }
    }

    @Test fun bubbleMetaStaysQuieterThanTheBodyText() {
        val t = ChatColorPresets.PASTEL.tones.first()
        assertTrue(contrastRatio(metaColor(t.bgLight, t.fgLight), t.bgLight) <= contrastRatio(t.fgLight, t.bgLight))
    }

    @Test fun presetIdsStoredBeforeTheRenameStillResolve() {
        assertEquals(ChatColorPresets.LEAF, ChatColorPresets.byId("whatsapp"))
        assertEquals(ChatColorPresets.OCEAN, ChatColorPresets.byId("imessage"))
        assertEquals(ChatColorPresets.LEAF, ChatColorPresets.byId("leaf"))
        assertEquals(ChatColorPresets.OCEAN, ChatColorPresets.byId("ocean"))
        assertEquals(ChatColorPresets.DEFAULT, ChatColorPresets.byId(null))
    }
}
