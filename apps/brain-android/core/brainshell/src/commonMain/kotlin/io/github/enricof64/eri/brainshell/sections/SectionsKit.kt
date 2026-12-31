// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.brainshell.sections

import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.BrainFontSize
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Inbox
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.VerticalDivider
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.chat.ui.PlatformBackHandler
import io.github.enricof64.eri.ui.components.BrainChip
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

// The layout pieces of the sections that Android's screens drew with (SPEC 552): list next to detail, the detail's bar,
// the filter chips, the empty page, the tag, the confirm dialog. Moved here from `androidApp` with Memorie.

/** From this width on the list and the detail stand side by side (an unfolded foldable, a tablet, an iPad). */
internal val ListDetailBreakpoint: Dp = 840.dp

/** List + detail. Wide: side by side (the list ~40%). Narrow: one or the other, the detail over the list with the back gesture. */
@Composable
internal fun ListDetail(
    hasSelection: Boolean,
    onCloseDetail: () -> Unit,
    list: @Composable (wide: Boolean) -> Unit,
    detail: @Composable (wide: Boolean) -> Unit,
    emptyDetail: @Composable () -> Unit = { EmptyHint(Icons.Rounded.Inbox, stringResource(Res.string.select_item)) },
) {
    BoxWithConstraints(Modifier.fillMaxSize()) {
        if (maxWidth >= ListDetailBreakpoint) {
            Row(Modifier.fillMaxSize()) {
                Box(Modifier.weight(0.4f).fillMaxHeight()) { list(true) }
                VerticalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                Surface(color = MaterialTheme.colorScheme.surfaceContainerLowest, modifier = Modifier.weight(0.6f).fillMaxHeight()) {
                    if (hasSelection) detail(true) else emptyDetail()
                }
            }
        } else {
            if (hasSelection) PlatformBackHandler(onBack = onCloseDetail)
            AnimatedContent(hasSelection, transitionSpec = { fadeIn() togetherWith fadeOut() }, label = "ld") { sel ->
                if (sel) detail(false) else list(false)
            }
        }
    }
}

/** The detail's bar on a narrow screen: back (close, when wide) + title + actions. */
@Composable
internal fun DetailTopBar(title: String, wide: Boolean, onBack: () -> Unit, actions: @Composable () -> Unit = {}) {
    val c = BrainTheme.colors
    Row(
        Modifier.fillMaxWidth().height(52.dp).padding(horizontal = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        IconButton(onClick = onBack) {
            Icon(
                if (wide) Icons.Rounded.Close else Icons.AutoMirrored.Rounded.ArrowBack,
                contentDescription = stringResource(if (wide) Res.string.kit_close else Res.string.kit_back), tint = c.t1,
            )
        }
        Text(title, style = BrainType.cardTitle.copy(fontSize = BrainFontSize.s15), color = c.t1, maxLines = 1, modifier = Modifier.weight(1f))
        actions()
    }
}

/** A row of filter chips that scrolls sideways (BrainChip: outline / filled). */
@Composable
internal fun <T> ChipRow(
    items: List<T>,
    selected: T?,
    label: (T) -> String,
    onSelect: (T?) -> Unit,
    allLabel: String? = stringResource(Res.string.chip_all),
    gutter: Dp = 16.dp,
    /** Several or computed selections; default: `== selected`. */
    isSelected: ((T) -> Boolean)? = null,
) {
    Row(
        Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = gutter, vertical = 4.dp),
        horizontalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        if (allLabel != null) BrainChip(allLabel, selected == null, { onSelect(null) })
        items.forEach { it ->
            BrainChip(label(it), isSelected?.invoke(it) ?: (it == selected), { onSelect(if (isSelected == null && it == selected) null else it) })
        }
    }
}

/** A page with nothing to show: an icon in a soft square, one sentence. */
@Composable
internal fun EmptyHint(icon: ImageVector, text: String, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    Column(modifier.fillMaxSize().padding(Space.xl), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.Center) {
        Box(Modifier.size(52.dp).clip(RoundedCornerShape(Radii.row)).background(c.s2), contentAlignment = Alignment.Center) {
            Icon(icon, null, tint = c.t2)
        }
        Spacer(Modifier.height(Space.md))
        Text(text, style = BrainType.bodySmall, color = c.t2, textAlign = TextAlign.Center)
    }
}

@Composable
internal fun ConfirmDialog(title: String, text: String, confirm: String, onConfirm: () -> Unit, onDismiss: () -> Unit, destructive: Boolean = false) {
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(title) },
        text = { Text(text) },
        confirmButton = {
            TextButton(onClick = { onConfirm(); onDismiss() }) {
                Text(confirm, color = if (destructive) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.primary)
            }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.action_cancel)) } },
    )
}

/** A small tag: a data-colour dot and the text in t2 (the colour is only on the dot). */
@Composable
internal fun Tag(text: String, color: Color = BrainTheme.colors.t3) {
    val c = BrainTheme.colors
    Row(
        Modifier.clip(CircleShape).border(1.dp, c.line, CircleShape).padding(horizontal = 8.dp, vertical = 3.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(5.dp),
    ) {
        Box(Modifier.size(6.dp).clip(CircleShape).background(color))
        Text(text, style = BrainType.label.copy(fontSize = BrainFontSize.s11_5), color = c.t2, maxLines = 1)
    }
}

/** Label above its value, on one line; nothing when the value is blank. */
@Composable
internal fun MetaLine(label: String, value: String?) {
    if (value.isNullOrBlank()) return
    Row(Modifier.fillMaxWidth().padding(vertical = 3.dp)) {
        Text(label, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.weight(0.35f))
        Text(value, style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(0.65f))
    }
}

/** Space at the bottom of the lists (above the navigation bar or the floating button). */
internal val ListBottomPadding = PaddingValues(bottom = 96.dp)
