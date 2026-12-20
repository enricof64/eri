// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.ModelChoiceState
import io.github.enricof64.eri.chat.conversation.ModelPins
import io.github.enricof64.eri.chat.ui.PickerGroups
import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.shared.history.CodeModelList
import io.github.enricof64.eri.shared.history.PickerSurface
import io.github.enricof64.eri.shared.model.BrainJson
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

// One model catalog, one picker: ERI Chat and ERI Code differ only by the `surface` data of the catalog. Fictional data only.
class UnifiedPickerTest {
    private fun api(id: String) = CodeModelInfo("v/$id", label = id, paid = true, cloud = true, codeRoles = listOf("executor"))

    @Test fun theServersSurfaceBlockIsRead() {
        val json = """{"results":[],"surface":{"name":"code","sliders":{"reasoning":true,"style":false},"default_row":false,
            "pins":true,"on_device":false,"roles":["executor","planner"]}}"""
        val s = BrainJson.decodeFromString(CodeModelList.serializer(), json).surface
        assertEquals(PickerSurface.CODE, s)
    }

    @Test fun anOlderServerSendsNoSurfaceAndTheClientKeepsItsOwnDefaults() {
        val list = BrainJson.decodeFromString(CodeModelList.serializer(), """{"results":[]}""")
        assertNull(list.surface)
        assertEquals(PickerSurface.CHAT, ModelChoiceState().surface)
    }

    @Test fun chatAndCodeDeclareTheirDifferencesAsData() {
        assertTrue(PickerSurface.CHAT.defaultRow && PickerSurface.CHAT.onDevice && PickerSurface.CHAT.sliders.style)
        // no on-device model (it has no server tools), no «automatic» row, no Style slider: data, not a second picker
        assertFalse(PickerSurface.CODE.defaultRow)
        assertFalse(PickerSurface.CODE.onDevice)
        assertFalse(PickerSurface.CODE.sliders.style)
        assertTrue(PickerSurface.CODE.pins && PickerSurface.CHAT.pins)
        assertEquals(listOf("executor", "planner"), PickerSurface.CODE.roles)
    }

    @Test fun theCloudGroupFollowsThePersonsPinsInCodeToo() {
        val rows = listOf(api("a"), api("b"), api("c"), api("d"), api("e"))
        // Code used to take the first three in the server's order (null pins); with the person's pins it is Chat's group
        val g = PickerGroups.of(rows, selected = "v/a", defaultId = null, pins = listOf("v/d", "v/b"))
        assertEquals(listOf("v/d", "v/b", "v/a"), g.main.map { it.id })
        assertEquals(listOf("v/c", "v/e"), g.more.map { it.id })
        assertEquals(listOf("v/d"), ModelPins.toggle(rows, listOf("v/d", "v/b"), "v/b"))
    }
}
