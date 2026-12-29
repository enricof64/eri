// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

/** The pure parts of the Beni detail screens: which debts an asset carries, which assets a debt is for, how a valuation is labelled. Nothing is computed here that the server did not say. */
object BeniView {
    /** The debts linked to [asset]: by the asset's own links or by the debt's `asset_ids` (either side may be the one the server filled), without repeats. */
    fun liabilitiesOf(asset: BeniAsset, all: List<BeniLiability>): List<BeniLiability> {
        val ids = asset.links?.liabilities.orEmpty().toSet()
        return all.filter { it.id in ids || asset.id in it.assetIds }
    }

    /** The assets [liability] is linked to, in the order of [all]. */
    fun assetsOf(liability: BeniLiability, all: List<BeniAsset>): List<BeniAsset> =
        all.filter { it.id in liability.assetIds || liability.id in it.links?.liabilities.orEmpty() }

    /** The family of a valuation source: `manual`, `purchase`, `appraisal`, `import`, `provider` (the part after the colon is a provider id, never shown as a label) or `other`. */
    fun sourceFamily(source: String): String {
        val head = source.substringBefore(':')
        return if (head in setOf("manual", "purchase", "appraisal", "import", "provider")) head else "other"
    }

    /** Newest first; dates are ISO so the text order is the date order. A valuation with no id keeps its place among equals. */
    fun newestFirst(rows: List<AssetValuation>): List<AssetValuation> = rows.sortedWith(compareByDescending<AssetValuation> { it.date }.thenByDescending { it.id ?: 0 })

    /** An estimate nobody approved yet: it is shown, but it is not the value of the asset. */
    fun isPending(v: AssetValuation): Boolean = !v.accepted

    /** The share of the company the register gives to the caller's own row (`kind == me`), or null when the register has none. */
    fun myPercent(e: BeniEntity): Double? = e.holders.firstOrNull { it.kind == "me" }?.percent

    /** Total owed on one currency only: debts of different currencies are never added. */
    fun owed(all: List<BeniLiability>, currency: String): Double = all.filter { it.currency == currency }.sumOf { it.principalResidual ?: 0.0 }
}
