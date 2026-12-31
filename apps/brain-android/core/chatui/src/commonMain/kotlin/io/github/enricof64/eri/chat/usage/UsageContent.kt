// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.usage

import io.github.enricof64.eri.ui.theme.Radii
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.shared.history.UsageReport
import io.github.enricof64.eri.shared.history.UsageRow
import io.github.enricof64.eri.shared.history.UsageRules
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.StatTile
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/**
 * Settings → Usage: what the assistant used, per day, model and agent (brain-assist SPEC §1007).
 *
 * Calm on purpose (dyslexia / ADHD): one plain sentence first, three numbers, ONE view at a time chosen with big buttons, no
 * motion, every bar carries its number in the list below, and a number nobody counted reads «not measured», never 0.
 */
@Composable
fun UsageContent(model: UsageModel, modifier: Modifier = Modifier) {
    val s by model.state.collectAsState()
    LaunchedEffect(model) { model.load() }
    val c = BrainTheme.colors
    Column(modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(Space.md)) {
        val r = s.report
        when {
            s.unavailable && r == null -> Text(stringResource(Res.string.usage_unavailable), style = MaterialTheme.typography.bodyMedium, color = c.t2)
            r == null && s.error != null -> Text(s.error.orEmpty(), style = MaterialTheme.typography.bodyMedium, color = c.rose)
            r == null -> Text(stringResource(Res.string.settings_loading), style = MaterialTheme.typography.bodySmall, color = c.t2)
            else -> UsageBody(model, s, r)
        }
    }
}

@Composable
private fun UsageBody(model: UsageModel, s: UsageUiState, r: UsageReport) {
    val c = BrainTheme.colors
    val tot = r.total
    val hasTokens = UsageRules.hasTokens(tot)
    val tokens = s.tokensMetric ?: hasTokens
    val cost = UsageRules.costText(tot.paidCost)
    val notMeasured = stringResource(Res.string.usage_not_measured)
    val sentence = when {
        tot.messages == 0 && tot.paidCalls == 0 -> stringResource(Res.string.usage_sum_none, r.days)
        !hasTokens -> stringResource(Res.string.usage_sum_answers, r.days, tot.messages)
        cost.isEmpty() -> stringResource(Res.string.usage_sum_tokens, r.days, tot.messages, UsageRules.compact(UsageRules.tokensOf(tot)))
        else -> stringResource(Res.string.usage_sum_tokens_paid, r.days, tot.messages, UsageRules.compact(UsageRules.tokensOf(tot)), cost)
    }
    Text(sentence, style = MaterialTheme.typography.bodyLarge, color = c.t1)
    Row(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
        StatTile(stringResource(Res.string.usage_kpi_answers), tot.messages.toString(), Modifier.weight(1f))
        StatTile(stringResource(Res.string.usage_kpi_tokens), if (hasTokens) UsageRules.compact(UsageRules.tokensOf(tot)) else notMeasured, Modifier.weight(1f))
        StatTile(stringResource(Res.string.usage_kpi_paid), cost.ifEmpty { "0" }, Modifier.weight(1f))
    }
    Choices(UsageRules.periods.map { it.toString() to stringResource(Res.string.usage_period, it) }, s.days.toString()) { model.setDays(it.toInt()) }
    Choices(
        listOf("day" to stringResource(Res.string.usage_view_day), "model" to stringResource(Res.string.usage_view_model), "agent" to stringResource(Res.string.usage_view_agent)),
        s.group,
    ) { model.setGroup(it) }
    if (r.canSystem) {
        Choices(listOf("me" to stringResource(Res.string.usage_scope_me), "system" to stringResource(Res.string.usage_scope_system)), s.scope) { model.setScope(it) }
    }
    if (hasTokens) {
        Choices(listOf("tokens" to stringResource(Res.string.usage_kpi_tokens), "answers" to stringResource(Res.string.usage_kpi_answers)), if (tokens) "tokens" else "answers") { model.setTokensMetric(it == "tokens") }
    }
    if (s.group == "day") DayBars(r, tokens) else RowList(r, tokens, notMeasured)
    if (UsageRules.coverage(tot) < 1.0) {
        Text(stringResource(Res.string.usage_partial, tot.measured, tot.measured + tot.unmeasured), style = MaterialTheme.typography.bodySmall, color = c.t2)
    }
    Text(stringResource(if (r.scope == "system") Res.string.usage_note_system else Res.string.usage_note_me), style = MaterialTheme.typography.bodySmall, color = c.t2)
    if (s.loading) Text(stringResource(Res.string.settings_loading), style = MaterialTheme.typography.bodySmall, color = c.t2)
    s.error?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = c.rose) }
}

/** A row of big buttons, one on: the person chooses one thing at a time. */
@Composable
private fun Choices(options: List<Pair<String, String>>, selected: String, onSelect: (String) -> Unit) {
    Row(horizontalArrangement = Arrangement.spacedBy(Space.sm), modifier = Modifier.fillMaxWidth()) {
        options.forEach { (id, label) ->
            BrainButton(label, onClick = { onSelect(id) }, filled = id == selected, height = 44.dp, modifier = Modifier.weight(1f))
        }
    }
}

@Composable
private fun DayBars(r: UsageReport, tokens: Boolean) {
    val c = BrainTheme.colors
    val days = UsageRules.fillDays(r)
    val values = days.map { UsageRules.value(it, tokens) }
    val max = maxOf(1L, values.maxOrNull() ?: 0L)
    val peak = values.indices.maxByOrNull { values[it] }?.takeIf { values[it] > 0 }
    val label = stringResource(if (tokens) Res.string.usage_chart_tokens else Res.string.usage_chart_answers, r.days)
    Row(
        Modifier.fillMaxWidth().height(140.dp).background(c.s1, RoundedCornerShape(Radii.iconTile)).padding(horizontal = Space.sm, vertical = Space.sm).semantics { contentDescription = label },
        horizontalArrangement = Arrangement.spacedBy(2.dp), verticalAlignment = Alignment.Bottom,
    ) {
        values.forEachIndexed { i, v ->
            Box(Modifier.weight(1f).fillMaxHeight(), contentAlignment = Alignment.BottomCenter) {
                if (v > 0) Box(Modifier.fillMaxWidth().fillMaxHeight(maxOf(0.02f, v.toFloat() / max)).background(if (i == peak) c.amber else c.aqua, RoundedCornerShape(Radii.track)))
            }
        }
    }
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
        Text(days.first().key, style = MaterialTheme.typography.bodySmall, color = c.t2)
        if (peak != null) Text(stringResource(Res.string.usage_peak, days[peak].key, UsageRules.compact(values[peak])), style = MaterialTheme.typography.bodySmall, color = c.t1)
        Text(days.last().key, style = MaterialTheme.typography.bodySmall, color = c.t2)
    }
}

@Composable
private fun RowList(r: UsageReport, tokens: Boolean, notMeasured: String) {
    val c = BrainTheme.colors
    val rows = UsageRules.listRows(r.rows, tokens)
    if (rows.isEmpty()) {
        Text(stringResource(Res.string.usage_empty), style = MaterialTheme.typography.bodyMedium, color = c.t2)
        return
    }
    Column(verticalArrangement = Arrangement.spacedBy(Space.md)) {
        rows.forEach { (row, pct) ->
            Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Text(nameOf(r.group, row), style = MaterialTheme.typography.titleSmall, color = c.t1)
                Box(Modifier.fillMaxWidth().height(10.dp).background(c.s3, RoundedCornerShape(5.dp))) {
                    Box(Modifier.fillMaxWidth(maxOf(0.01f, pct / 100f)).fillMaxHeight().background(c.aqua, RoundedCornerShape(5.dp)))
                }
                Text(detail(row, notMeasured), style = MaterialTheme.typography.bodySmall, color = c.t2)
            }
        }
    }
}

@Composable
private fun nameOf(group: String, row: UsageRow): String = when {
    group == "agent" && row.key == "eri" -> stringResource(Res.string.usage_agent_eri)
    group == "agent" && row.key.startsWith("source:") -> row.key.removePrefix("source:")
    group == "model" && (row.key == "default" || row.key.isEmpty()) -> stringResource(Res.string.usage_model_default)
    row.label.isNotBlank() -> row.label
    else -> row.key
}

@Composable
private fun detail(row: UsageRow, notMeasured: String): String {
    val parts = mutableListOf(stringResource(Res.string.usage_detail_answers, row.messages))
    parts += if (UsageRules.hasTokens(row)) stringResource(Res.string.usage_detail_tokens, UsageRules.compact(UsageRules.tokensOf(row))) else notMeasured
    UsageRules.costText(row.paidCost).takeIf { it.isNotEmpty() }?.let { parts += it }
    row.monthTokens?.takeIf { it > 0 }?.let { parts += stringResource(Res.string.usage_agent_month, UsageRules.compact(it)) }
    return parts.joinToString(" · ")
}
