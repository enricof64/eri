// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

class BeniGroupsTest {
    private fun asset(id: String, category: String = "other", status: String = "held") = BeniAsset(id = id, name = id, category = category, status = status)
    private fun assets(vararg x: BeniAsset, groups: List<AssetGroup>? = null) = Assets(meta = FinanceMeta(), assets = x.toList(), groups = groups)

    @Test fun noGroupsIsTheFlatListOfHeldAssets() {
        val s = BeniGroups.sections(assets(asset("a"), asset("b", status = "sold")))
        assertEquals(1, s.size)
        assertNull(s[0].key)
        assertEquals(listOf("a"), s[0].assets.map { it.id })
    }

    @Test fun sectionsKeepTheServerOrderAndSkipWhatIsNotHeld() {
        val groups = listOf(
            AssetGroup("investment_property", listOf("flat"), listOf(AssetTotal("EUR", 100.0, 1))),
            AssetGroup("valuables", listOf("watch", "old"), listOf(AssetTotal("EUR", 30.0, 1)), countNoValue = 0),
        )
        val s = BeniGroups.sections(assets(asset("watch", "watch"), asset("flat", "real_estate"), asset("old", "watch", status = "sold"), groups = groups))
        assertEquals(listOf("investment_property", "valuables"), s.map { it.key })
        assertEquals(listOf("flat"), s[0].assets.map { it.id })
        assertEquals(listOf("watch"), s[1].assets.map { it.id })
        assertEquals(30.0, s[1].totals.single().value)
    }

    @Test fun anAssetNoSectionNamesIsStillDrawnAndASectionMayNotRepeatOne() {
        val groups = listOf(AssetGroup("property", listOf("a", "a")), AssetGroup("vehicles", listOf("a", "missing")))
        val s = BeniGroups.sections(assets(asset("a"), asset("z"), groups = groups))
        assertEquals(listOf("property", "stakes_other"), s.map { it.key })
        assertEquals(listOf("a"), s[0].assets.map { it.id })
        assertEquals(listOf("z"), s[1].assets.map { it.id })
    }
}
