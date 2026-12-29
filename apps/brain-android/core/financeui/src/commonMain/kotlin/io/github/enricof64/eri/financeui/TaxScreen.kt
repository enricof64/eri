// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import io.github.enricof64.eri.finance.TaxController
import io.github.enricof64.eri.finance.TaxEstimate
import io.github.enricof64.eri.finance.TaxTriple
import io.github.enricof64.eri.finance.centsToUnits
import io.github.enricof64.eri.financeui.resources.*
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/** Text helpers of the screen, pure so a test can pin them. */
internal object TaxText {
    /** A rule or expense kind code as words: `health_expenses` becomes `Health expenses`. Codes come from the country packs, which are data, so the app cannot translate them. */
    fun kind(code: String): String = code.replace('_', ' ').trim().replaceFirstChar { it.uppercase() }

    /** `2027-06-01` from an ISO day; empty when there is none. */
    fun day(iso: String?): String = iso?.take(10)?.takeIf { it.length == 10 }.orEmpty()

    /** `2027-06-01 to 2027-06-30`, or the one day when both ends are the same or one is missing. */
    fun window(from: String, to: String): String {
        val a = day(from); val b = day(to)
        return if (a.isEmpty() || a == b) b.ifEmpty { a } else if (b.isEmpty()) a else "$a - $b"
    }
}

/**
 * The «Taxes» screen, full screen over the shell (opened from Settings): the ESTIMATE of one income year, read only (docs/dev/eri-finance-cashflow.md 27).
 * It says «estimate, not tax advice» above everything, shows no figure when the server has none, and offers no edit: the profile, the declared items
 * and the person's own parameters are changed on the web page.
 */
@Composable
internal fun TaxScreen(controller: TaxController, close: () -> Unit) {
    LaunchedEffect(controller) { controller.start() }
    val ui by controller.state.collectAsState()
    Surface(Modifier.fillMaxSize(), color = BrainTheme.colors.bg) {
        Column(
            Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing).verticalScroll(rememberScrollState()).padding(horizontal = Space.margin, vertical = Space.sm),
            verticalArrangement = Arrangement.spacedBy(Space.cardGap),
        ) {
            TextButton(close) { Text(stringResource(Res.string.back), style = BrainType.label, color = BrainTheme.colors.t2) }
            Text(stringResource(Res.string.tx_title), style = BrainType.screenTitle, color = BrainTheme.colors.t1, modifier = Modifier.semantics { heading() })
            Text(stringResource(Res.string.tx_disclaimer), style = BrainType.meta, color = BrainTheme.colors.amber)
            if (ui.year > 0) Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.SpaceBetween) {
                TextButton({ controller.shiftYear(-1) }) { Text(stringResource(Res.string.tx_year_prev)) }
                Text(stringResource(Res.string.tx_year, ui.year), style = BrainType.cardTitle, color = BrainTheme.colors.t1)
                TextButton({ controller.shiftYear(1) }) { Text(stringResource(Res.string.tx_year_next)) }
            }
            LoadBox(ui.view, onRetry = controller::reload) { t: TaxEstimate ->
                if (!t.hasFigure) NoFigureCard(t) else {
                    ParametersCard(t)
                    EstimateCard(t)
                    ReliefCard(t)
                    CalendarCard(t)
                    ItemsCard(t)
                    CaveatsCard(t)
                }
            }
        }
    }
}

@Composable
private fun NoFigureCard(t: TaxEstimate) {
    val c = BrainTheme.colors
    BrainCard {
        Text(stringResource(Res.string.tx_nofigure_title), style = BrainType.cardTitle, color = c.t1)
        val words = when (t.state) {
            "needs_profile" -> stringResource(Res.string.tx_state_needs_profile)
            "needs_partner_consent" -> stringResource(Res.string.tx_state_needs_partner)
            "no_pack" -> stringResource(Res.string.tx_state_no_pack)
            "refused" -> stringResource(Res.string.tx_state_refused)
            else -> stringResource(Res.string.tx_state_unavailable)
        }
        Text(words, style = BrainType.bodySmall, color = c.t2, modifier = Modifier.padding(top = Space.xs))
    }
}

@Composable
private fun Line(label: String, value: String, strong: Boolean = false) {
    val c = BrainTheme.colors
    Row(Modifier.fillMaxWidth().padding(top = Space.xs), horizontalArrangement = Arrangement.SpaceBetween) {
        Text(label, style = if (strong) BrainType.body else BrainType.bodySmall, color = if (strong) c.t1 else c.t2, modifier = Modifier.weight(1f))
        Text(value, style = if (strong) BrainType.cardTitle else BrainType.bodySmall, color = c.t1)
    }
}

@Composable
private fun ParametersCard(t: TaxEstimate) {
    val c = BrainTheme.colors
    BrainCard {
        Text(stringResource(Res.string.tx_params), style = BrainType.cardTitle, color = c.t1)
        t.profile?.let { p ->
            Line(stringResource(Res.string.tx_country), p.country.ifBlank { "-" })
            if (p.situation.isNotBlank()) Line(stringResource(Res.string.tx_household), TaxText.kind(p.situation) + if (p.members > 0) " (${p.members})" else "")
            Line(stringResource(Res.string.tx_filing), stringResource(if (p.filingMode == "joint") Res.string.tx_filing_joint else Res.string.tx_filing_separate))
        }
        t.pack?.let { k ->
            val custom = k.used != "pack"
            Line(stringResource(Res.string.tx_pack), stringResource(Res.string.tx_pack_value, k.country, k.taxYear, k.version, TaxText.day(k.asOf).ifBlank { "-" }))
            if (custom) Text(k.label ?: stringResource(Res.string.tx_pack_custom), style = BrainType.meta, color = c.amber, modifier = Modifier.padding(top = Space.xs))
            if (k.used == "custom_fallback") Text(stringResource(Res.string.tx_pack_fallback), style = BrainType.meta, color = c.t3)
        }
        t.lowestConfidence?.let { Text(stringResource(Res.string.tx_confidence, TaxText.kind(it)), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = Space.xs)) }
    }
}

@Composable
private fun rangeText(t: TaxTriple, cur: String): String {
    val style = rememberNumberStyle()
    return stringResource(Res.string.tx_range, FinanceFormat.money(t.low.centsToUnits(), cur, style), FinanceFormat.money(t.high.centsToUnits(), cur, style))
}

@Composable
private fun EstimateCard(t: TaxEstimate) {
    val c = BrainTheme.colors
    val style = rememberNumberStyle()
    val cur = t.currency.ifBlank { "EUR" }
    fun money(v: Long) = FinanceFormat.money(v.centsToUnits(), cur, style)
    val liability = t.liability ?: return
    val balance = t.balance ?: return
    BrainCard {
        Text(stringResource(Res.string.tx_estimate), style = BrainType.overline, color = c.t3)
        Text(money(liability.expected), style = BrainType.bigNumber, color = c.t1, modifier = Modifier.padding(top = Space.xs))
        Text(stringResource(Res.string.tx_liability), style = BrainType.meta, color = c.t3)
        Text(rangeText(liability, cur), style = BrainType.meta, color = c.t3)
        val owed = balance.expected > 0
        val refund = balance.expected < 0
        Line(stringResource(if (refund) Res.string.tx_balance_refund else if (owed) Res.string.tx_balance_owed else Res.string.tx_balance_settled), money(kotlin.math.abs(balance.expected)), strong = true)
        Text(stringResource(Res.string.tx_balance_range, money(balance.low), money(balance.high)), style = BrainType.meta, color = c.t3)
        t.advance?.let { a ->
            Line(stringResource(Res.string.tx_withheld), money(a.withheldCents))
            Line(stringResource(Res.string.tx_paid), money(a.paidCents))
            Text(stringResource(Res.string.tx_advance_note), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = Space.xs))
        }
        t.reserve?.let { r ->
            if (r.plannedCents > 0) {
                Line(stringResource(Res.string.tx_reserve), money(r.plannedCents), strong = true)
                r.dueBy?.let { Text(stringResource(Res.string.tx_reserve_due, TaxText.day(it)), style = BrainType.meta, color = c.t3) }
                r.monthlyCents?.let { Text(stringResource(Res.string.tx_reserve_monthly, money(it)), style = BrainType.meta, color = c.t3) }
            } else Text(stringResource(Res.string.tx_reserve_none), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = Space.xs))
        }
    }
}

@Composable
private fun ReliefCard(t: TaxEstimate) {
    if (t.credits.isEmpty() && t.deductions.isEmpty()) return
    val c = BrainTheme.colors
    val style = rememberNumberStyle()
    val cur = t.currency.ifBlank { "EUR" }
    fun money(v: Long) = FinanceFormat.money(v.centsToUnits(), cur, style)
    BrainCard {
        if (t.credits.isNotEmpty()) {
            Text(stringResource(Res.string.tx_credits), style = BrainType.cardTitle, color = c.t1)
            t.credits.forEach { k ->
                Line(TaxText.kind(k.kind) + if (k.refundable) " (" + stringResource(Res.string.tx_refundable) + ")" else "", money(k.cents))
                if (k.lostCents > 0) Text(stringResource(Res.string.tx_credit_lost, money(k.lostCents)), style = BrainType.meta, color = c.amber)
            }
        }
        if (t.deductions.isNotEmpty()) {
            Text(stringResource(Res.string.tx_deductions), style = BrainType.cardTitle, color = c.t1, modifier = Modifier.padding(top = if (t.credits.isNotEmpty()) Space.sm else Space.xs))
            t.deductions.forEach { d -> Line(TaxText.kind(d.kind), stringResource(Res.string.tx_effect, money(d.effectCents))) }
        }
    }
}

@Composable
private fun CalendarCard(t: TaxEstimate) {
    if (t.schedule.isEmpty()) return
    val c = BrainTheme.colors
    BrainCard {
        Text(stringResource(Res.string.tx_calendar), style = BrainType.cardTitle, color = c.t1)
        t.schedule.forEach { s -> Line(TaxText.kind(s.kind), TaxText.window(s.from, s.to)) }
        Text(stringResource(Res.string.tx_calendar_note), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = Space.xs))
    }
}

@Composable
private fun ItemsCard(t: TaxEstimate) {
    val c = BrainTheme.colors
    val style = rememberNumberStyle()
    val cur = t.currency.ifBlank { "EUR" }
    BrainCard {
        Text(stringResource(Res.string.tx_items), style = BrainType.cardTitle, color = c.t1)
        if (t.items.isEmpty()) Text(stringResource(Res.string.tx_items_none), style = BrainType.bodySmall, color = c.t2, modifier = Modifier.padding(top = Space.xs))
        t.items.forEach { i ->
            Line(TaxText.kind(i.kind), FinanceFormat.money(i.baseCents.centsToUnits(), cur, style))
            val state = stringResource(if (i.state == "confirmed") Res.string.tx_item_confirmed else Res.string.tx_item_proposed)
            val warn = if ("no_evidence" in i.warnings) " · " + stringResource(Res.string.tx_item_no_evidence) else ""
            Text(state + warn, style = BrainType.meta, color = if (i.state == "confirmed" && warn.isEmpty()) c.t3 else c.amber)
        }
        Text(stringResource(Res.string.tx_items_note), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = Space.xs))
    }
}

@Composable
private fun CaveatsCard(t: TaxEstimate) {
    if (t.atRiskRules.isEmpty() && t.skippedUnknown.isEmpty() && t.notModelled.isEmpty() && t.warnings.isEmpty()) return
    val c = BrainTheme.colors
    BrainCard {
        Text(stringResource(Res.string.tx_caveats), style = BrainType.cardTitle, color = c.t1)
        if (t.atRiskRules.isNotEmpty()) Text(stringResource(Res.string.tx_at_risk, t.atRiskRules.joinToString { TaxText.kind(it) }), style = BrainType.bodySmall, color = c.amber, modifier = Modifier.padding(top = Space.xs))
        if (t.skippedUnknown.isNotEmpty()) Text(stringResource(Res.string.tx_skipped, t.skippedUnknown.joinToString { TaxText.kind(it) }), style = BrainType.bodySmall, color = c.t2, modifier = Modifier.padding(top = Space.xs))
        // the server's own sentences for a gap of the pack: English data of the country pack
        t.notModelled.forEach { g -> Text(g.note.ifBlank { TaxText.kind(g.id) }, style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = Space.xs)) }
    }
}
