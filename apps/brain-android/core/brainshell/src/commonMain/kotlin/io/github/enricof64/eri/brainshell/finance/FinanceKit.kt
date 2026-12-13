// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.finance

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AccountBalance
import androidx.compose.material.icons.rounded.ExpandLess
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material.icons.rounded.Info
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.brainshell.sections.Pill
import io.github.enricof64.eri.finance.FinanceLoad
import io.github.enricof64.eri.finance.FinanceReason
import io.github.enricof64.eri.finance.Offline
import io.github.enricof64.eri.finance.TotalBasis
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource

// The pieces every finance screen shares (SPEC §906): the loading / unavailable / offline states of a read, the line under each
// total that says what it includes, a "not available with this provider" hint (never a zero), and the data table that stands in for a
// chart for a screen reader. No amounts are logged anywhere in this module.

/** One read of the contract as a screen: a spinner, the reason it has nothing, or the content (with a banner when it is the cached copy). */
@Composable
internal fun <T> FinanceLoadBox(
    load: FinanceLoad<T>,
    onRetry: () -> Unit,
    modifier: Modifier = Modifier,
    content: @Composable (T) -> Unit,
) {
    when (load) {
        is FinanceLoad.Loading -> Box(modifier.fillMaxWidth().padding(Space.xxl), contentAlignment = Alignment.Center) {
            CircularProgressIndicator(color = BrainTheme.colors.t2, strokeWidth = 2.dp, modifier = Modifier.size(24.dp))
        }
        is FinanceLoad.Unavailable -> FinanceStateCard(load.reason, onRetry, modifier)
        is FinanceLoad.Ready -> Column(modifier, verticalArrangement = Arrangement.spacedBy(Space.cardGap)) {
            load.offline?.let { OfflineBanner(it) }
            content(load.data)
        }
    }
}

/** «Offline · last updated 3 days ago»: the data are the last good copy, not a fresh answer. */
@Composable
internal fun OfflineBanner(offline: Offline) {
    val text = if (offline.daysOld <= 0) stringResource(Res.string.fin_offline_today) else pluralStringResource(Res.plurals.fin_offline_days, offline.daysOld, offline.daysOld)
    Pill(text, color = BrainTheme.colors.amber)
}

/** What a screen says when a read has nothing: off, not linked, refused, too new for this app, or just unreachable (with a retry). */
@Composable
internal fun FinanceStateCard(reason: FinanceReason, onRetry: () -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val (title, body, retry) = when (reason) {
        FinanceReason.DISABLED -> Triple(Res.string.fin_state_disabled_title, Res.string.fin_state_disabled_body, false)
        FinanceReason.NOT_LINKED, FinanceReason.NO_BANK_ACCOUNTS -> Triple(Res.string.fin_state_not_linked_title, Res.string.fin_state_not_linked_body, false)
        FinanceReason.AUTH -> Triple(Res.string.fin_state_error_title, Res.string.fin_state_auth_body, false)
        FinanceReason.DECODE -> Triple(Res.string.fin_state_error_title, Res.string.fin_state_decode_body, false)
        else -> Triple(Res.string.fin_state_error_title, Res.string.fin_state_error_body, true)
    }
    Column(modifier.fillMaxWidth().padding(Space.xl), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(Space.sm)) {
        Box(Modifier.size(52.dp).clip(RoundedCornerShape(14.dp)).background(c.s2), contentAlignment = Alignment.Center) {
            Icon(if (reason == FinanceReason.AUTH) Icons.Rounded.Lock else Icons.Rounded.AccountBalance, null, tint = c.t2)
        }
        Text(stringResource(title), style = BrainType.cardTitle, color = c.t1, textAlign = TextAlign.Center)
        Text(stringResource(body), style = BrainType.bodySmall, color = c.t2, textAlign = TextAlign.Center)
        if (retry) TextButton(onClick = onRetry) { Text(stringResource(Res.string.fin_state_retry)) }
    }
}

/**
 * Under every total: where it comes from and as of when, and on tap what it includes and leaves out. This is the rule of the whole
 * page: a number never stands alone, so two apps that disagree can be compared by reading these lines.
 */
@Composable
internal fun BasisLine(basis: TotalBasis, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    var open by rememberSaveable { mutableStateOf(false) }
    val summary = listOfNotNull(
        basis.source.takeIf { it.isNotBlank() }?.let { stringResource(Res.string.fin_basis_source, it) },
        basis.asOf?.takeIf { it.isNotBlank() }?.let { stringResource(Res.string.fin_basis_as_of, it) },
    ).joinToString(" · ")
    val toggle = stringResource(Res.string.fin_basis_toggle)
    Column(modifier.clickable(onClickLabel = toggle) { open = !open }.semantics { role = Role.Button }.padding(vertical = Space.xs)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Icon(Icons.Rounded.Info, null, tint = c.t3, modifier = Modifier.size(14.dp))
            Spacer(Modifier.width(Space.sm))
            Text(summary.ifEmpty { toggle }, style = BrainType.meta, color = c.t3, modifier = Modifier.weight(1f))
            Icon(if (open) Icons.Rounded.ExpandLess else Icons.Rounded.ExpandMore, null, tint = c.t3, modifier = Modifier.size(16.dp))
        }
        if (open) {
            Spacer(Modifier.height(Space.xs))
            if (basis.includes.isNotEmpty()) Text(stringResource(Res.string.fin_basis_includes, basis.includes.joinToString(", ")), style = BrainType.meta, color = c.t2)
            if (basis.excludes.isNotEmpty()) Text(stringResource(Res.string.fin_basis_excludes, basis.excludes.joinToString(", ")), style = BrainType.meta, color = c.t2)
            if (basis.note.isNotBlank()) Text(basis.note, style = BrainType.meta, color = c.t2)
        }
    }
}

/** A block the provider cannot supply: one line, never an empty chart or a row of zeros. */
@Composable
internal fun NotAvailableHint(modifier: Modifier = Modifier, text: String = stringResource(Res.string.fin_unavailable_provider)) {
    Text(text, style = BrainType.meta, color = BrainTheme.colors.t3, modifier = modifier.padding(vertical = Space.xs))
}

/** The same numbers as a chart, as a table: shown on request and read by a screen reader as rows (SPEC §906). */
@Composable
internal fun ChartDataTable(rows: List<Pair<String, String>>, headerLeft: String, headerRight: String, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    var open by rememberSaveable { mutableStateOf(false) }
    Column(modifier.fillMaxWidth()) {
        TextButton(onClick = { open = !open }) {
            Text(stringResource(if (open) Res.string.fin_data_hide else Res.string.fin_data_show), style = BrainType.label, color = c.t2)
        }
        if (open) {
            Row(Modifier.fillMaxWidth().padding(vertical = 2.dp)) {
                Text(headerLeft, style = BrainType.overline, color = c.t3, modifier = Modifier.weight(1f))
                Text(headerRight, style = BrainType.overline, color = c.t3)
            }
            rows.forEach { (left, right) ->
                Row(Modifier.fillMaxWidth().padding(vertical = 2.dp).semantics(mergeDescendants = true) { contentDescription = "$left, $right" }) {
                    Text(left, style = BrainType.meta, color = c.t2, modifier = Modifier.weight(1f))
                    Text(right, style = BrainType.meta, color = c.t1)
                }
            }
        }
    }
}

/** A circle with two letters: the stand-in for an institution or holding logo (logos arrive from the provider at run time and are cached, never bundled). */
@Composable
internal fun InitialsCircle(name: String, modifier: Modifier = Modifier, size: Int = 36) {
    val c = BrainTheme.colors
    Box(modifier.size(size.dp).clip(CircleShape).background(c.s3), contentAlignment = Alignment.Center) {
        Text(FinanceView.initials(name), style = BrainType.label, color = c.t1)
    }
}
