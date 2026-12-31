// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.BrainFontSize
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.RoundedCornerShape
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
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.attachment_file_cd
import io.github.enricof64.eri.chatui.resources.attachment_open_cd
import io.github.enricof64.eri.shared.history.HistoryAttachment
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource

/**
 * SPEC §666: the attachments of one message, for the person's own messages and for received ones alike. Pictures are
 * thumbnails (a compact grid from two on), documents a file card, anything else the chip. A tap opens the picture in the
 * full-screen viewer, or the stored copy with the system ([MessageActions.onOpenAttachment]); without a stored copy nothing opens.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun MessageAttachments(attachments: List<HistoryAttachment>, actions: MessageActions, maxWidth: Dp, alignEnd: Boolean, stateKey: String) {
    if (attachments.isEmpty()) return
    val loader = actions.imageLoader
    val pics = if (loader != null) attachments.filter { AttachmentPreviewRules.kindOf(it, true) == PreviewKind.PICTURE } else emptyList()
    val tile = AttachmentPreviewRules.tileDp(pics.size)
    var viewerAt by remember(stateKey) { mutableStateOf<Int?>(null) }
    val open: (HistoryAttachment) -> (() -> Unit)? = { a -> actions.onOpenAttachment?.takeIf { a.available }?.let { o -> { o(a) } } }
    FlowRow(
        horizontalArrangement = Arrangement.spacedBy(6.dp, if (alignEnd) Alignment.End else Alignment.Start),
        verticalArrangement = Arrangement.spacedBy(6.dp), modifier = Modifier.widthIn(max = maxWidth),
    ) {
        attachments.forEach { a ->
            val chip: @Composable () -> Unit = { AttachmentChip(a, open(a)) }
            when (AttachmentPreviewRules.kindOf(a, loader != null)) {
                PreviewKind.PICTURE -> if (loader != null) AttachmentThumb(a, loader, onOpen = { viewerAt = pics.indexOf(a) }, tileDp = tile, onFailed = chip)
                PreviewKind.FILE_CARD -> AttachmentFileCard(a, open(a))
                PreviewKind.CHIP -> chip()
            }
        }
    }
    viewerAt?.let { i ->
        if (loader != null) AttachmentImageViewer(pics, i, loader, onOpenExternal = actions.onOpenAttachment) { viewerAt = null }
    }
}

/** A document: a type badge (PDF, DOC...), the name and the size; a button when a stored copy can be opened. */
@Composable
fun AttachmentFileCard(a: HistoryAttachment, onOpen: (() -> Unit)?) {
    val c = BrainTheme.colors
    val family = AttachmentPreviewRules.familyOf(a.mime, a.name)
    val cd = if (onOpen != null) stringResource(Res.string.attachment_open_cd, a.name) else stringResource(Res.string.attachment_file_cd, a.name)
    val tap = if (onOpen != null) Modifier.clickable(role = Role.Button, onClickLabel = cd, onClick = onOpen) else Modifier
    Row(
        Modifier.widthIn(max = AttachmentPreviewRules.CARD_MAX_W_DP.dp).clip(RoundedCornerShape(Radii.row)).background(c.s2).then(tap)
            .padding(8.dp).semantics { contentDescription = cd },
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Box(Modifier.size(40.dp).clip(RoundedCornerShape(Radii.chip)).background(c.t3.copy(alpha = 0.18f)), contentAlignment = Alignment.Center) {
            Text(family.label, style = BrainType.mono.copy(fontSize = BrainFontSize.s11), color = c.t2, maxLines = 1)
        }
        Column(Modifier.padding(end = 4.dp)) {
            Text(a.name, style = BrainType.label, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
            a.size?.takeIf { it > 0 }?.let { Text(humanSize(it), style = BrainType.bodySmall.copy(fontSize = BrainFontSize.s11), color = c.t3, maxLines = 1) }
        }
    }
}
