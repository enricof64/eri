// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/** One section of the Beni list as the server drew it (SPEC §922.1): its subtotals are over the same assets the grand total counts. */
@Serializable
data class AssetGroup(
    /** `property`, `investment_property`, `vehicles`, `valuables` or `stakes_other`; a key this client does not know is still drawn, under the generic title. */
    val key: String,
    @SerialName("asset_ids") val assetIds: List<String> = emptyList(),
    /** One per currency: never added together. */
    val totals: List<AssetTotal> = emptyList(),
    @SerialName("count_no_value") val countNoValue: Int = 0,
)

/** A section ready to draw: [key] is null for the flat list of an older server. */
data class BeniSection(val key: String?, val assets: List<BeniAsset>, val totals: List<AssetTotal>, val countNoValue: Int)

object BeniGroups {
    /**
     * The held assets in the server's sections, in the server's order. An asset no section names goes last, in a section of its own with no
     * subtotal: nothing is dropped. No `groups` (an older server) = one section with no key and no subtotals, i.e. the flat list.
     */
    fun sections(a: Assets): List<BeniSection> {
        val shown = a.assets.filter { it.status == "held" }
        val groups = a.groups
        if (groups.isNullOrEmpty()) return listOf(BeniSection(null, shown, emptyList(), 0))
        val byId = shown.associateBy { it.id }
        val seen = HashSet<String>()
        val out = ArrayList<BeniSection>()
        for (g in groups) {
            val mine = g.assetIds.mapNotNull { byId[it] }.filter { seen.add(it.id) }
            if (mine.isNotEmpty()) out.add(BeniSection(g.key, mine, g.totals, g.countNoValue))
        }
        val rest = shown.filter { it.id !in seen }
        if (rest.isNotEmpty()) out.add(BeniSection("stakes_other", rest, emptyList(), 0))
        return out
    }
}
