// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.ui.draw.clip
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.defaultMinSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.phone.R
import io.github.enricof64.eri.phone.domain.LabelledValue
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType

/**
 * «Which number?» when a contact with several numbers is added to Favourites. One row per number, the label as TEXT
 * (never colour alone), 56dp tall at least, the sheet scrolls so it still works at font scale 1.6. [preselected] only
 * marks the number the contact already calls («Used now»); tapping a row stores it and closes.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun FavouriteNumberSheet(options: List<LabelledValue>, preselected: Int, onPick: (String) -> Unit, onDismiss: () -> Unit) {
    val c = BrainTheme.colors
    ModalBottomSheet(onDismiss, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true), containerColor = c.bg, contentColor = c.t1) {
        Column(
            Modifier.fillMaxWidth().navigationBarsPadding().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 4.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Text(stringResource(R.string.favourite_pick_title), style = BrainType.cardTitle, color = c.t1)
            val shape = RoundedCornerShape(14.dp)
            val usedNow = stringResource(R.string.favourite_pick_used_now)
            options.forEachIndexed { i, o ->
                val label = o.customLabel ?: typeLabel(o.typeKey)
                Row(
                    Modifier.fillMaxWidth().defaultMinSize(minHeight = 56.dp).clip(shape).background(c.s1).border(1.dp, c.line, shape)
                        .selectable(selected = i == preselected, role = Role.Button, onClick = { onPick(o.value) }).padding(horizontal = 14.dp, vertical = 10.dp),
                    verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    Column(Modifier.weight(1f)) {
                        Text(label, style = BrainType.label, color = c.t2)
                        Text(o.value, style = BrainType.body, color = c.t1)
                        if (i == preselected) Text(usedNow, style = BrainType.meta, color = c.t3)
                    }
                    if (i == preselected) Icon(Icons.Rounded.Check, null, tint = c.t2, modifier = Modifier.size(22.dp))
                }
            }
            BrainButton(stringResource(R.string.favourite_pick_cancel), onDismiss, filled = false, height = 56.dp, modifier = Modifier.fillMaxWidth())
        }
    }
}

