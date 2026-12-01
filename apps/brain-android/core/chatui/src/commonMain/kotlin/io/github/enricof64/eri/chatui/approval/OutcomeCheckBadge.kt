// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.approval

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.size
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ErrorOutline
import androidx.compose.material.icons.rounded.HelpOutline
import androidx.compose.material.icons.rounded.TaskAlt
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.outcome_check_match
import io.github.enricof64.eri.chatui.resources.outcome_check_mismatch
import io.github.enricof64.eri.chatui.resources.outcome_check_unknown
import io.github.enricof64.eri.shared.model.OutcomeCheck
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource

/**
 * The outcome check of an executed approval (SPEC §420): green when the server acted on what the person approved, amber when
 * that cannot be verified, red with both names when it acted on something else. Nothing is drawn without a verdict (flag off,
 * an older server, `skipped`). Same three states as the web's badge.
 */
@Composable
fun OutcomeCheckBadge(check: OutcomeCheck?, modifier: Modifier = Modifier) {
    if (check == null) return
    val c = BrainTheme.colors
    val (icon, tint, text) = when (check.verdict) {
        "match" -> Triple(Icons.Rounded.TaskAlt, c.wa,  // the theme's green (both themes)
             stringResource(Res.string.outcome_check_match))
        "mismatch" -> Triple(Icons.Rounded.ErrorOutline, c.rose, stringResource(Res.string.outcome_check_mismatch, check.expected, check.found))
        else -> Triple(Icons.Rounded.HelpOutline, c.amber, stringResource(Res.string.outcome_check_unknown))
    }
    Row(modifier.semantics { contentDescription = text }, verticalAlignment = Alignment.Top, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        Icon(icon, null, Modifier.size(14.dp), tint = tint)
        Text(text, style = BrainType.meta, color = tint)
    }
}
