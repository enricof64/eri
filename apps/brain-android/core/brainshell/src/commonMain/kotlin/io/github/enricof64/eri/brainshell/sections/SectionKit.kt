// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.brainshell.sections

import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.BrainFontSize
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.Column
import androidx.compose.runtime.LaunchedEffect
import io.github.enricof64.eri.ui.platform.rememberToaster
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.BrainCardHeader
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.*

// Redesign v1 for the «Altro» sub-sections: the same names the sections used
// from core/designsystem (SectionCard, Pill), restyled here so every section
// gets the new look without touching the shared module (Chat/Notes/Tasks use
// the originals until their own redesign).

/**
 * Section card (redesign v1): BrainCard (radius 22, 16×18, `line`), header
 * with a 20 dp t2 icon, 14.5 title, optional trailing and a chevron when it
 * opens something. [accent] is data colour: shown only as a small dot.
 */
@Composable
fun SectionCard(
    title: String,
    icon: ImageVector,
    accent: Color,
    modifier: Modifier = Modifier,
    trailing: (@Composable () -> Unit)? = null,
    onClick: (() -> Unit)? = null,
    content: @Composable () -> Unit,
) {
    @Suppress("UNUSED_VARIABLE") val dataColour = accent
    BrainCard(modifier, onClick = onClick) {
        BrainCardHeader(title, icon) {
            trailing?.invoke()
            if (onClick != null) Icon(Icons.Rounded.ChevronRight, stringResource(Res.string.action_open_named, title), tint = BrainTheme.colors.t3, modifier = Modifier.size(20.dp))
        }
        Spacer(Modifier.height(12.dp))
        content()
    }
}

/**
 * Compact label (counts, times, states): outline `line` pill with Mono-ish
 * text t2; [color] (data) becomes a dot, and tints the icon.
 */
@Composable
fun Pill(text: String, modifier: Modifier = Modifier, color: Color = BrainTheme.colors.t3, icon: ImageVector? = null) {
    val c = BrainTheme.colors
    Row(
        modifier.clip(CircleShape).border(1.dp, c.line, CircleShape).padding(horizontal = 9.dp, vertical = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(5.dp),
    ) {
        if (icon != null) Icon(icon, null, tint = color, modifier = Modifier.size(14.dp))
        else Box(Modifier.size(6.dp).clip(CircleShape).background(color))
        Text(text, style = BrainType.label.copy(fontSize = BrainFontSize.s12), color = c.t2, maxLines = 1)
    }
}

/** 40 dp leading tile: an initials circle (contacts) or a 12-radius square with an icon (Grafo, Wiki, …). */
@Composable
fun LeadingTile(icon: ImageVector? = null, initials: String? = null, tint: Color = BrainTheme.colors.t2) {
    val c = BrainTheme.colors
    val shape = if (initials != null) CircleShape else androidx.compose.foundation.shape.RoundedCornerShape(Radii.iconTile)
    Box(
        Modifier.size(40.dp).clip(shape).background(c.s2).border(1.dp, if (initials != null) c.line2 else Color.Transparent, shape),
        contentAlignment = Alignment.Center,
    ) {
        if (initials != null) Text(initials, style = BrainType.label.copy(fontSize = BrainFontSize.s13, fontWeight = androidx.compose.ui.text.font.FontWeight.SemiBold), color = c.t1)
        else if (icon != null) Icon(icon, null, tint = tint, modifier = Modifier.size(20.dp))
    }
}

/**
 * Directory row (Contatti, Grafo, Wiki, Documenti, Chiamate): no card, a
 * 1 px divider, 40 dp leading tile, title 15.5 + meta t3, optional trailing.
 */
@Composable
fun DirectoryRow(
    title: String,
    selected: Boolean,
    onClick: () -> Unit,
    leading: @Composable () -> Unit,
    meta: String? = null,
    body: String? = null,
    trailing: (@Composable () -> Unit)? = null,
    titleLines: Int = 1,
) {
    val c = BrainTheme.colors
    androidx.compose.foundation.layout.Column(
        Modifier.fillMaxWidth().background(if (selected) c.s2 else Color.Transparent).clickable(onClick = onClick),
    ) {
        Row(Modifier.padding(horizontal = 20.dp, vertical = 13.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            leading()
            androidx.compose.foundation.layout.Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                Text(title, style = BrainType.body.copy(fontSize = BrainFontSize.s15_5), color = c.t1, maxLines = titleLines, overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis)
                meta?.takeIf { it.isNotBlank() }?.let { Text(it, style = BrainType.meta, color = c.t3, maxLines = 1, overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis) }
                body?.takeIf { it.isNotBlank() }?.let { Text(it, style = BrainType.meta, color = c.t2, maxLines = 2, overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis) }
            }
            trailing?.invoke()
        }
        androidx.compose.material3.HorizontalDivider(Modifier.padding(horizontal = 20.dp), thickness = 1.dp, color = c.line)
    }
}

/**
 * Intestazione di sezione (redesign v1): titolo grande 600 30 + sottotitolo
 * t2 13.5, azioni a destra.
 */
@Composable
fun SectionHeader(title: String, subtitle: String? = null, trailing: (@Composable () -> Unit)? = null) {
    val c = BrainTheme.colors
    Row(
        Modifier.fillMaxWidth().padding(start = 20.dp, end = 12.dp, top = 6.dp, bottom = 16.dp),
        verticalAlignment = Alignment.Bottom,
    ) {
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Text(title, style = BrainType.screenTitle, color = c.t1)
            subtitle?.let { Text(it, style = BrainType.bodySmall.copy(fontSize = BrainFontSize.s13_5), color = c.t2) }
        }
        trailing?.invoke()
    }
}

/** Messaggio breve (esito di un'azione) come toast, poi consumato. */
@Composable
fun SnackMessage(message: String?, consume: () -> Unit) {
    val toast = rememberToaster()
    LaunchedEffect(message) {
        if (message != null) {
            toast(message)
            consume()
        }
    }
}
