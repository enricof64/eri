// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material.icons.rounded.Visibility
import androidx.compose.material.icons.rounded.VisibilityOff
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.finance.FinanceSection
import io.github.enricof64.eri.financeui.resources.*
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/** The label of a scope: Personal or Family. */
@Composable
internal fun scopeLabel(s: FinanceSection): String =
    stringResource(if (s == FinanceSection.HOME) Res.string.scope_personal else Res.string.scope_family)

/** «Personal ▾»: the scope switch in the top bar. Drawn only when the server offers more than one scope. */
@Composable
internal fun ScopePill(sections: List<FinanceSection>, current: FinanceSection, onSelect: (FinanceSection) -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    var open by remember { mutableStateOf(false) }
    val desc = stringResource(Res.string.scope_pill_desc)
    Box(modifier) {
        Row(
            Modifier.heightIn(min = 48.dp).clip(CircleShape).clickable(role = Role.Button, onClickLabel = desc) { open = true }
                .semantics { contentDescription = desc }.padding(horizontal = Space.xs),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Row(
                Modifier.heightIn(min = 32.dp).clip(CircleShape).border(1.dp, c.line2, CircleShape).padding(start = 12.dp, end = 6.dp),
                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(2.dp),
            ) {
                Text(scopeLabel(current), style = BrainType.label, color = c.t1, maxLines = 1)
                Icon(Icons.Rounded.ExpandMore, null, tint = c.t2, modifier = Modifier.size(20.dp))
            }
        }
        DropdownMenu(open, { open = false }) {
            sections.forEach { s -> DropdownMenuItem({ Text(scopeLabel(s)) }, { open = false; onSelect(s) }) }
        }
    }
}

/** The eye: hides every amount on every screen (see [AmountsVisibility]). */
@Composable
internal fun HideAmountsButton(hidden: Boolean, onToggle: () -> Unit) {
    val label = stringResource(if (hidden) Res.string.amounts_show else Res.string.amounts_hide)
    IconButton(onClick = onToggle) {
        Icon(if (hidden) Icons.Rounded.VisibilityOff else Icons.Rounded.Visibility, label, tint = BrainTheme.colors.t1)
    }
}
