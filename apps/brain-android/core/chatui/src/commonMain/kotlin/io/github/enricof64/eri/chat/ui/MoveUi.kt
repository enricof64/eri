// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.ui

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Snackbar
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Popup
import androidx.compose.ui.window.PopupProperties
import io.github.enricof64.eri.chat.history.ProjectMoveFlow
import io.github.enricof64.eri.chatui.resources.*
import kotlinx.coroutines.delay
import org.jetbrains.compose.resources.stringResource

/**
 * The one-line question before a move that changes who can read the chat: «This chat will become visible to members of <space>. Move?»
 * (or «will no longer be visible» when it leaves a space). [spaceName] says the name of a space id.
 */
@Composable
fun MoveConfirmDialog(flow: ProjectMoveFlow, spaceName: (String?) -> String) {
    val p by flow.pending.collectAsState()
    val pending = p ?: return
    val name = spaceName(pending.spaceId)
    AlertDialog(
        onDismissRequest = flow::cancel,
        title = { Text(stringResource(Res.string.move_confirm_title)) },
        text = { Text(stringResource(if (pending.narrowing) Res.string.move_confirm_narrow else Res.string.move_confirm_widen, name)) },
        confirmButton = { TextButton(onClick = flow::confirm) { Text(stringResource(Res.string.move)) } },
        dismissButton = { TextButton(onClick = flow::cancel) { Text(stringResource(Res.string.cancel)) } },
    )
}

/** How long «Moved to … · Undo» stays on screen. */
const val MOVED_NOTICE_MS = 9_000L

/** «Moved to <project> · Undo» at the bottom of the screen after any move; Undo moves the chat back (to its previous project and space). */
@Composable
fun MovedSnackbar(flow: ProjectMoveFlow) {
    val n by flow.notice.collectAsState()
    val notice = n ?: return
    LaunchedEffect(notice) { delay(MOVED_NOTICE_MS); if (flow.notice.value === notice) flow.dismissNotice() }
    val text = if (notice.projectName != null) stringResource(Res.string.moved_to, notice.projectName) else stringResource(Res.string.moved_out)
    Popup(alignment = Alignment.BottomCenter, properties = PopupProperties(focusable = false)) {
        Box(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 24.dp), contentAlignment = Alignment.BottomCenter) {
            Snackbar(action = { TextButton(onClick = flow::undo) { Text(stringResource(Res.string.moved_undo)) } }) { Text(text) }
        }
    }
}
