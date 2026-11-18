package io.github.enricof64.eri.chatui.composer

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.AttachFile
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.CreateNewFolder
import androidx.compose.material.icons.rounded.Image
import androidx.compose.material.icons.rounded.PhotoCamera
import androidx.compose.material.icons.rounded.PhotoLibrary
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.data.PendingAttachment
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.chat_attach
import io.github.enricof64.eri.chatui.resources.chat_attach_camera
import io.github.enricof64.eri.chatui.resources.chat_attach_camera_denied
import io.github.enricof64.eri.chatui.resources.chat_attach_failed
import io.github.enricof64.eri.chatui.resources.chat_attach_files
import io.github.enricof64.eri.chatui.resources.chat_attach_photos
import io.github.enricof64.eri.chatui.resources.chat_attach_remove
import io.github.enricof64.eri.chatui.resources.chat_attach_too_big
import io.github.enricof64.eri.chatui.resources.chat_attach_too_many
import io.github.enricof64.eri.chatui.resources.chat_folder_link
import io.github.enricof64.eri.chatui.resources.chat_folders_failed
import io.github.enricof64.eri.chatui.resources.offline_attach_blocked
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.delay
import org.jetbrains.compose.resources.stringResource

/** The «+» of the composer: photo library, camera (when there is one), files. */
@Composable
fun AttachButton(controller: io.github.enricof64.eri.chatui.ChatController, tools: ComposerTools, enabled: Boolean) {
    val c = BrainTheme.colors
    var open by remember { mutableStateOf(false) }
    val label = stringResource(Res.string.chat_attach)
    Box {
        Box(
            Modifier.size(44.dp).clip(CircleShape).background(c.s2).border(BorderStroke(1.dp, c.line), CircleShape)
                .clickable(enabled = enabled) { open = true }.semantics { contentDescription = label },
            contentAlignment = Alignment.Center,
        ) { Icon(Icons.Rounded.Add, null, tint = if (enabled) c.t2 else c.t3, modifier = Modifier.size(22.dp)) }
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            if (tools.canPickPhotos) DropdownMenuItem(
                text = { Text(stringResource(Res.string.chat_attach_photos)) }, leadingIcon = { Icon(Icons.Rounded.PhotoLibrary, null) },
                onClick = { open = false; controller.pick(PickKind.PHOTOS) },
            )
            if (tools.canTakePhoto) DropdownMenuItem(
                text = { Text(stringResource(Res.string.chat_attach_camera)) }, leadingIcon = { Icon(Icons.Rounded.PhotoCamera, null) },
                onClick = { open = false; controller.pick(PickKind.CAMERA) },
            )
            if (tools.canPickFiles) DropdownMenuItem(
                text = { Text(stringResource(Res.string.chat_attach_files)) }, leadingIcon = { Icon(Icons.Rounded.AttachFile, null) },
                onClick = { open = false; controller.pick(PickKind.FILES) },
            )
            DropdownMenuItem(
                text = { Text(stringResource(Res.string.chat_folder_link)) }, leadingIcon = { Icon(Icons.Rounded.CreateNewFolder, null) },
                onClick = { open = false; controller.openFolderPicker() },
            )
        }
    }
}

/** The chips of what will be sent: a thumbnail for a photo, the file icon otherwise, the name, an X. */
@Composable
fun AttachmentChips(items: List<PendingAttachment>, onRemove: (String) -> Unit) {
    if (items.isEmpty()) return
    Row(
        Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = Space.md, vertical = Space.xs),
        horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically,
    ) { items.forEach { AttachmentChip(it, onRemove = { onRemove(it.id) }) } }
}

@Composable
private fun AttachmentChip(a: PendingAttachment, onRemove: () -> Unit) {
    val c = BrainTheme.colors
    val remove = stringResource(Res.string.chat_attach_remove)
    Row(
        Modifier.height(44.dp).clip(RoundedCornerShape(14.dp)).background(c.s2).border(BorderStroke(1.dp, c.line), RoundedCornerShape(14.dp)),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(Modifier.size(44.dp).background(c.s3), contentAlignment = Alignment.Center) {
            val t = a.thumb
            if (t != null) Image(t, null, Modifier.size(44.dp), contentScale = ContentScale.Crop)
            else Icon(if (a.isImage) Icons.Rounded.Image else Icons.Rounded.AttachFile, null, Modifier.size(20.dp), tint = c.t2)
        }
        Text(a.name, style = BrainType.label, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis,
            modifier = Modifier.widthIn(max = 140.dp).padding(horizontal = 8.dp))
        Box(Modifier.size(36.dp).clickable(onClick = onRemove).semantics { contentDescription = remove }, contentAlignment = Alignment.Center) {
            Icon(Icons.Rounded.Close, null, Modifier.size(16.dp), tint = c.t3)
        }
    }
}

/** The one-line notice of the last pick that did not go through (cleared after a few seconds or on tap). */
@Composable
fun AttachmentNoticeLine(controller: io.github.enricof64.eri.chatui.ChatController) {
    var notice by remember { mutableStateOf<AttachmentNotice?>(null) }
    LaunchedEffect(controller) { controller.attachmentNotices.collect { notice = it } }
    LaunchedEffect(notice) { if (notice != null) { delay(5000); notice = null } }
    val n = notice ?: return
    Text(
        stringResource(
            when (n) {
                AttachmentNotice.TOO_MANY -> Res.string.chat_attach_too_many
                AttachmentNotice.TOO_BIG -> Res.string.chat_attach_too_big
                AttachmentNotice.CAMERA_DENIED -> Res.string.chat_attach_camera_denied
                AttachmentNotice.FAILED -> Res.string.chat_attach_failed
                AttachmentNotice.FOLDERS_FAILED -> Res.string.chat_folders_failed
                AttachmentNotice.OFFLINE -> Res.string.offline_attach_blocked
            },
        ),
        style = BrainType.bodySmall, color = BrainTheme.colors.rose,
        modifier = Modifier.fillMaxWidth().clickable { notice = null }.padding(horizontal = Space.md + 4.dp, vertical = Space.xs),
    )
}

/** An attachment of a message already sent (or loaded from history): the name with an icon, like Android's. */
@Composable
fun SentAttachmentChip(a: io.github.enricof64.eri.shared.history.HistoryAttachment) {
    val c = BrainTheme.colors
    Row(
        Modifier.height(32.dp).clip(CircleShape).background(c.s2).padding(horizontal = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(if (a.kind == "image" || a.mime?.startsWith("image/") == true) Icons.Rounded.Image else Icons.Rounded.AttachFile, null, Modifier.size(15.dp), tint = c.t2)
        androidx.compose.foundation.layout.Spacer(Modifier.size(6.dp))
        Text(a.name, style = BrainType.label, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.widthIn(max = 180.dp))
    }
}
