// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.heightIn
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.KeyboardArrowRight
import androidx.compose.material3.Icon
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.ui.components.BrainCard
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import io.github.enricof64.eri.finance.Afford
import io.github.enricof64.eri.finance.CategoryRule
import io.github.enricof64.eri.finance.CategoryRules
import io.github.enricof64.eri.finance.FinanceLoad
import io.github.enricof64.eri.finance.SubscriptionItem
import io.github.enricof64.eri.finance.Subscriptions
import io.github.enricof64.eri.finance.conditionsText
import io.github.enricof64.eri.financeui.resources.*
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource

private enum class PlanPart { SUBS, AFFORD, RULES }

/**
 * The Plan tab (SPEC §943): the recurring payments, «can I afford it?» and the categorisation rules, all READ ONLY. Each part exists only when the
 * server declares its capability ([io.github.enricof64.eri.finance.subscriptionsVisible] and its two siblings); a part the server does not offer
 * is not drawn as an empty card. A rule is not edited here: it is a condition tree, and the answer for a change is the chat.
 */
@Composable
internal fun PlanScreen(session: FinanceSession, subs: Boolean, afford: Boolean, rules: Boolean, backHandler: @Composable (enabled: Boolean, onBack: () -> Unit) -> Unit = { _, _ -> }) {
    val parts = listOfNotNull(PlanPart.SUBS.takeIf { subs }, PlanPart.AFFORD.takeIf { afford }, PlanPart.RULES.takeIf { rules })
    if (parts.isEmpty()) return
    // one part: shown directly. Several: one entry row each (no segmented control, so no word is ever cut); a row opens its screen with a Back arrow.
    var open by rememberSaveable { mutableStateOf<String?>(null) }
    val part = if (parts.size == 1) parts.first() else parts.firstOrNull { it.name == open }
    backHandler(parts.size > 1 && part != null) { open = null }
    Column(verticalArrangement = Arrangement.spacedBy(Space.cardGap)) {
        if (part == null) PlanEntries(parts) { open = it.name }
        else {
            if (parts.size > 1) SubHeader(partLabel(part), onBack = { open = null })
            when (part) {
                PlanPart.SUBS -> SubscriptionsView(session)
                PlanPart.AFFORD -> AffordView(session)
                PlanPart.RULES -> RulesView(session)
            }
        }
    }
}

/** The three ways into the Plan, one row each (48 dp or more, read as a button). */
@Composable
private fun PlanEntries(parts: List<PlanPart>, onOpen: (PlanPart) -> Unit) {
    val c = BrainTheme.colors
    BrainCard {
        parts.forEachIndexed { i, p ->
            if (i > 0) HorizontalDivider(color = c.line)
            val name = partLabel(p)
            val label = stringResource(Res.string.pl_entry_open, name)
            Row(
                Modifier.fillMaxWidth().heightIn(min = 56.dp).clickable(onClickLabel = label) { onOpen(p) }.semantics { role = Role.Button }.padding(vertical = Space.sm),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(name, style = BrainType.body, color = c.t1, modifier = Modifier.weight(1f))
                Icon(Icons.AutoMirrored.Rounded.KeyboardArrowRight, null, tint = c.t3)
            }
        }
    }
}

@Composable
private fun partLabel(p: PlanPart): String = stringResource(
    when (p) {
        PlanPart.SUBS -> Res.string.pl_zone_subs
        PlanPart.AFFORD -> Res.string.pl_zone_afford
        PlanPart.RULES -> Res.string.pl_zone_rules
    },
)

// ── subscriptions ────────────────────────────────────────────────────────────

@Composable
private fun SubscriptionsView(session: FinanceSession) {
    LaunchedEffect(session) { session.subscriptions.start() }
    val ui by session.subscriptions.state.collectAsState()
    val style = rememberNumberStyle()
    val cur = rememberBudgetCurrency(session)
    LoadBox(ui.subscriptions, onRetry = session.subscriptions::reload) { s: Subscriptions ->
        if (s.items.isEmpty() && s.maybe.isEmpty()) {
            BrainCard {
                Text(stringResource(Res.string.pl_subs_title), style = BrainType.cardTitle, color = BrainTheme.colors.t1)
                Text(stringResource(Res.string.pl_subs_empty_title), style = BrainType.body, color = BrainTheme.colors.t1, modifier = Modifier.padding(top = Space.sm))
                Text(stringResource(Res.string.pl_subs_empty_body), style = BrainType.bodySmall, color = BrainTheme.colors.t2)
            }
        } else SubscriptionsContent(s, cur, style)
    }
}

@Composable
private fun cadenceLabel(c: String): String = when (c) {
    "weekly" -> stringResource(Res.string.pl_cad_weekly)
    "biweekly" -> stringResource(Res.string.pl_cad_biweekly)
    "monthly" -> stringResource(Res.string.pl_cad_monthly)
    "quarterly" -> stringResource(Res.string.pl_cad_quarterly)
    "semiannual" -> stringResource(Res.string.pl_cad_semiannual)
    "annual" -> stringResource(Res.string.pl_cad_annual)
    else -> c
}

@Composable
private fun eventLabel(kind: String): String = stringResource(
    when (kind) {
        "price_up" -> Res.string.pl_ev_price_up
        "price_down" -> Res.string.pl_ev_price_down
        "late" -> Res.string.pl_ev_late
        "ended_candidate" -> Res.string.pl_ev_ended_candidate
        "renewal" -> Res.string.pl_ev_renewal
        "trial_to_paid" -> Res.string.pl_ev_trial_to_paid
        else -> Res.string.pl_ev_overlap
    },
)

@Composable
private fun SubscriptionsContent(s: Subscriptions, cur: String, style: NumberStyle) {
    val c = BrainTheme.colors
    val date = rememberFriendlyDate()
    BrainCard {
        Text(stringResource(Res.string.pl_subs_title), style = BrainType.cardTitle, color = c.t1)
        Text(stringResource(Res.string.pl_subs_yearly, FinanceFormat.money(s.yearlyTotal, cur, style, cents = true)), style = BrainType.amount, color = c.t1, modifier = Modifier.padding(top = Space.sm))
        if (s.items.any { it.isShared }) Text(stringResource(Res.string.pl_subs_shared_note), style = BrainType.meta, color = c.t3)
        Text(stringResource(Res.string.pl_subs_note), style = BrainType.meta, color = c.t3)
    }
    val dated = s.calendar()
    if (dated.isNotEmpty()) BrainCard {
        Text(stringResource(Res.string.pl_subs_calendar), style = BrainType.cardTitle, color = c.t1)
        dated.forEachIndexed { i, it ->
            if (i > 0) HorizontalDivider(color = c.line)
            val amount = FinanceFormat.MINUS + FinanceFormat.money(it.amount, cur, style, cents = true)
            Row(Modifier.fillMaxWidth().padding(vertical = Space.sm).describe(stringResource(Res.string.pl_subs_row_desc, it.name, amount, date(it.nextDue))), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(it.name, style = BrainType.body, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    Text(date(it.nextDue), style = BrainType.meta, color = c.t3)
                    if (it.overdue && !it.expectedOn.isNullOrBlank()) Text(stringResource(Res.string.pl_subs_not_seen, date(it.expectedOn)), style = BrainType.meta, color = c.amber)
                }
                Column(horizontalAlignment = Alignment.End) {
                    Text(amount, style = BrainType.body, color = c.t1, maxLines = 1)
                    if (it.isShared) Text(shareLine(it, cur, style), style = BrainType.meta, color = c.t3, maxLines = 1)
                }
            }
        }
    }
    val stopped = s.items.filter { it.overdue && it.nextDue.isNullOrBlank() && !it.expectedOn.isNullOrBlank() }
    if (stopped.isNotEmpty()) BrainCard {
        Text(stringResource(Res.string.pl_subs_not_seen_title), style = BrainType.cardTitle, color = c.t1)
        stopped.forEach {
            Row(Modifier.fillMaxWidth().padding(top = Space.sm), verticalAlignment = Alignment.CenterVertically) {
                Text(it.name, style = BrainType.body, color = c.t1, modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text(stringResource(Res.string.pl_subs_not_seen, date(it.expectedOn)), style = BrainType.meta, color = c.amber, maxLines = 1)
            }
        }
    }
    val ranked = s.ranking()
    if (ranked.isNotEmpty()) BrainCard {
        Text(stringResource(Res.string.pl_subs_ranking), style = BrainType.cardTitle, color = c.t1)
        val widths = ChartMath.relativeWidths(ranked.map { it.yearly })
        ranked.forEachIndexed { i, it -> RankRow(it, widths[i], cur, style) }
    }
    val moved = s.items.mapNotNull { item -> item.priceMove()?.let { item to it } }
    if (moved.isNotEmpty()) BrainCard {
        Text(stringResource(Res.string.pl_subs_price), style = BrainType.cardTitle, color = c.t1)
        moved.forEach { (item, move) ->
            val up = move.second > move.first
            Text(
                (if (up) "▲ " else "▼ ") + stringResource(Res.string.pl_subs_price_line, item.name, FinanceFormat.money(move.first, cur, style, cents = true), FinanceFormat.money(move.second, cur, style, cents = true)),
                style = BrainType.bodySmall, color = if (up) c.amber else c.aqua, modifier = Modifier.padding(top = Space.sm),
            )
        }
    }
    val events = s.knownEvents()
    if (events.isNotEmpty()) BrainCard {
        Text(stringResource(Res.string.pl_subs_events), style = BrainType.cardTitle, color = c.t1)
        events.forEach {
            Text(eventLabel(it.kind), style = BrainType.body, color = c.t1, modifier = Modifier.padding(top = Space.sm))
            if (it.basis.isNotBlank()) Text(it.basis, style = BrainType.meta, color = c.t3)
        }
    }
    if (s.maybe.isNotEmpty()) BrainCard {
        Text(pluralStringResource(Res.plurals.pl_subs_maybe, s.maybe.size, s.maybe.size), style = BrainType.cardTitle, color = c.t1)
        s.maybe.forEach {
            Row(Modifier.fillMaxWidth().padding(top = Space.sm), verticalAlignment = Alignment.CenterVertically) {
                Text(it.name, style = BrainType.body, color = c.t1, modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text(stringResource(Res.string.pl_subs_amount_cadence, FinanceFormat.money(it.amount, cur, style, cents = true), cadenceLabel(it.cadence)), style = BrainType.bodySmall, color = c.t2, maxLines = 1)
            }
        }
    }
}

/** «Your share 50% · of 35.00 total»: the viewer's part is the row's main figure, the whole payment is the small line (SPEC 1010). */
@Composable
private fun shareLine(it: SubscriptionItem, cur: String, style: NumberStyle): String =
    stringResource(Res.string.pl_subs_share_of_total, FinanceFormat.share(it.sharePercent ?: 100.0, style) + "%", FinanceFormat.money(it.totalAmount ?: it.amount, cur, style, cents = true))

@Composable
private fun RankRow(it: SubscriptionItem, width: Float, cur: String, style: NumberStyle) {
    val c = BrainTheme.colors
    val state = when (it.state) {
        "paused" -> stringResource(Res.string.pl_state_paused)
        "ended" -> stringResource(Res.string.pl_state_ended)
        else -> null
    }
    Column(Modifier.fillMaxWidth().padding(top = Space.sm)) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Text(it.name, style = BrainType.body, color = c.t1, modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(FinanceFormat.money(it.yearly, cur, style, cents = true), style = BrainType.amount, color = c.t1, maxLines = 1)
        }
        ShareBar(width, c.aqua, Modifier.padding(vertical = Space.xs))
        Text(
            listOfNotNull(stringResource(Res.string.pl_subs_amount_cadence, FinanceFormat.money(it.amount, cur, style, cents = true), cadenceLabel(it.cadence)),
                if (it.isShared) shareLine(it, cur, style) else null, state).joinToString(" · "),
            style = BrainType.meta, color = c.t3,
        )
    }
}

// ── «can I afford it?» ───────────────────────────────────────────────────────

@Composable
private fun AffordView(session: FinanceSession) {
    val ui by session.afford.state.collectAsState()
    val style = rememberNumberStyle()
    val cur = rememberBudgetCurrency(session)
    val c = BrainTheme.colors
    BrainCard {
        Text(stringResource(Res.string.pl_af_title), style = BrainType.cardTitle, color = c.t1)
        Text(stringResource(Res.string.pl_af_intro), style = BrainType.bodySmall, color = c.t2, modifier = Modifier.padding(top = Space.xs, bottom = Space.sm))
        Column(verticalArrangement = Arrangement.spacedBy(Space.sm)) {
            OutlinedTextField(
                value = ui.amount, onValueChange = session.afford::setAmount, singleLine = true,
                label = { Text(stringResource(Res.string.pl_af_amount, FinanceFormat.symbol(cur))) },
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal), isError = ui.invalid,
                modifier = Modifier.fillMaxWidth(),
            )
            OutlinedTextField(
                value = ui.date, onValueChange = session.afford::setDate, singleLine = true,
                label = { Text(stringResource(Res.string.pl_af_date)) },
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number), isError = ui.invalid,
                modifier = Modifier.fillMaxWidth(),
            )
            if (ui.invalid) Text(stringResource(Res.string.pl_af_invalid), style = BrainType.meta, color = c.rose)
            BrainButton(stringResource(Res.string.pl_af_go), session.afford::ask)
        }
    }
    ui.answer?.let { LoadBox(it, onRetry = session.afford::ask) { a: Afford -> AffordAnswer(a, cur, style) } }
}

@Composable
private fun verdictLabel(key: String): String = stringResource(
    when (key) {
        "room" -> Res.string.pl_af_verdict_room
        "tight" -> Res.string.pl_af_verdict_tight
        "buffer" -> Res.string.pl_af_verdict_buffer
        "no" -> Res.string.pl_af_verdict_no
        else -> Res.string.pl_af_verdict_unknown
    },
)

@Composable
private fun termLabel(term: String): String = stringResource(
    when (term) {
        "L" -> Res.string.pl_af_term_L
        "I" -> Res.string.pl_af_term_I
        "B" -> Res.string.pl_af_term_B
        "R" -> Res.string.pl_af_term_R
        "E" -> Res.string.pl_af_term_E
        "V" -> Res.string.pl_af_term_V
        "C" -> Res.string.pl_af_term_C
        "safe" -> Res.string.pl_af_term_safe
        "X" -> Res.string.pl_af_term_X
        else -> Res.string.pl_af_term_after
    },
)

@Composable
private fun AffordAnswer(a: Afford, cur: String, style: NumberStyle) {
    val c = BrainTheme.colors
    val v = a.verdictKey()
    // direction is never colour alone: a mark and the words
    val mark = when (v) { "room", "tight" -> "▲ "; "buffer", "no" -> "▼ "; else -> "? " }
    BrainCard {
        Text(mark + verdictLabel(v), style = BrainType.cardTitle, color = when (v) { "room" -> c.aqua; "tight", "buffer" -> c.amber; "no" -> c.rose; else -> c.t1 })
        a.after?.let { cents ->
            val money = FinanceFormat.signed(cents / 100.0, cur, style)
            Text(
                a.horizon?.takeIf { it.isNotBlank() }?.let { stringResource(Res.string.pl_af_after, money, it) } ?: stringResource(Res.string.pl_af_after_open, money),
                style = BrainType.body, color = c.t1, modifier = Modifier.padding(top = Space.sm),
            )
        }
        if (a.asOf.isNotBlank()) Text(stringResource(Res.string.pl_af_asof, rememberFriendlyDate()(a.asOf)), style = BrainType.meta, color = c.t3)
        a.notices.forEach { Text(it, style = BrainType.meta, color = c.amber, modifier = Modifier.padding(top = Space.xs)) }
    }
    val steps = a.shownSteps()
    if (steps.isNotEmpty()) BrainCard {
        Text(stringResource(Res.string.pl_af_steps), style = BrainType.cardTitle, color = c.t1)
        steps.forEach { KeyValue(termLabel(it.term), FinanceFormat.signed(it.cents / 100.0, cur, style)) }
    }
    if (a.missing.isNotEmpty()) BrainCard {
        Text(stringResource(Res.string.pl_af_missing), style = BrainType.cardTitle, color = c.t1)
        a.missing.forEach { Text(it, style = BrainType.bodySmall, color = c.t2, modifier = Modifier.padding(top = Space.xs)) }
    }
}

// ── rules ────────────────────────────────────────────────────────────────────

@Composable
private fun RulesView(session: FinanceSession) {
    LaunchedEffect(session) { session.rules.start() }
    val ui by session.rules.state.collectAsState()
    LoadBox(ui.rules, onRetry = session.rules::reload) { r: CategoryRules -> RulesContent(r) }
}

@Composable
private fun RulesContent(r: CategoryRules) {
    val c = BrainTheme.colors
    BrainCard {
        Text(stringResource(Res.string.pl_rules_title), style = BrainType.cardTitle, color = c.t1)
        if (r.uncategorised > 0) Text(pluralStringResource(Res.plurals.pl_rules_uncategorised, r.uncategorised, r.uncategorised), style = BrainType.body, color = c.t1, modifier = Modifier.padding(top = Space.sm))
        Text(stringResource(Res.string.pl_rules_readonly), style = BrainType.meta, color = c.t3)
    }
    if (r.rules.isEmpty()) {
        BrainCard {
            Text(stringResource(Res.string.pl_rules_empty_title), style = BrainType.body, color = c.t1)
            Text(stringResource(Res.string.pl_rules_empty_body), style = BrainType.bodySmall, color = c.t2)
        }
        return
    }
    BrainCard {
        r.rules.forEachIndexed { i, rule -> if (i > 0) HorizontalDivider(color = c.line); RuleRow(rule) }
        if (r.basis.isNotBlank()) Text(r.basis, style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = Space.sm))
    }
}

@Composable
private fun RuleRow(rule: CategoryRule) {
    val c = BrainTheme.colors
    val origin = stringResource(
        when (rule.origin) {
            "learned" -> Res.string.pl_rules_origin_learned
            "accepted_llm" -> Res.string.pl_rules_origin_accepted_llm
            else -> Res.string.pl_rules_origin_person
        },
    )
    val tags = listOfNotNull(origin, stringResource(Res.string.pl_rules_ask).takeIf { rule.mode == "ask" }, stringResource(Res.string.pl_rules_off).takeIf { !rule.enabled }).joinToString(" · ")
    val counts = listOfNotNull(
        pluralStringResource(Res.plurals.pl_rules_hits, rule.hits, rule.hits).takeIf { rule.hits > 0 },
        pluralStringResource(Res.plurals.pl_rules_now, rule.matchesNow, rule.matchesNow).takeIf { rule.matchesNow > 0 },
    ).joinToString(" · ")
    Column(Modifier.fillMaxWidth().padding(vertical = Space.sm)) {
        Text(stringResource(Res.string.pl_rules_to, rule.category), style = BrainType.body, color = if (rule.enabled) c.t1 else c.t3)
        conditionsText(rule.conditions).takeIf { it.isNotBlank() }?.let { Text(it, style = BrainType.bodySmall, color = c.t2) }
        Text(tags, style = BrainType.meta, color = c.t3)
        if (counts.isNotEmpty()) Text(counts, style = BrainType.meta, color = c.t3)
    }
}
