// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance.app.push

/**
 * What an ERI Finance notification is, from the push: only a kind and a count, never a balance, an account or a payee. The push carries
 * `brain://finance/<kind>` and a body that is just a number; the phone writes the sentence in its own language, so a server that put a
 * figure in the text could not make it appear. Pure, unit-tested.
 */
enum class FinanceAlertKind(val path: String, val channelId: String) {
    BUDGET("budget", "budget_alerts_v1"),
    TAX("tax", "tax_deadlines_v1"),
    SYNC("sync", "sync_issues_v1");

    companion object {
        const val ROOT = "brain://finance"

        /** The kind a link names (`brain://finance/budget`); null for anything else, including this app's bare root. */
        fun of(link: String?): FinanceAlertKind? {
            if (link == null || link.length > 128 || !link.startsWith("$ROOT/")) return null
            val seg = link.removePrefix("$ROOT/").substringBefore('?').trimEnd('/')
            return entries.firstOrNull { it.path == seg }
        }

        /** [count]: a whole number in the body, 1..99999; anything else (text, a figure with a currency) is ignored. */
        fun count(body: String): Int? = Regex("^\\d{1,5}$").matchEntire(body.trim())?.value?.toIntOrNull()?.takeIf { it > 0 }
    }
}
