// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.share

import io.github.enricof64.eri.ui.theme.assistantLabel
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AddTask
import androidx.compose.material.icons.rounded.AttachFile
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.Description
import androidx.compose.material.icons.rounded.Image
import androidx.compose.material.icons.rounded.Link
import androidx.compose.material.icons.rounded.MusicNote
import androidx.compose.material.icons.rounded.PictureAsPdf
import androidx.compose.material.icons.rounded.Psychology
import androidx.compose.material3.AssistChip
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.model.ServerConfirm
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.share.FileKind
import io.github.enricof64.eri.shared.share.ShareFile
import io.github.enricof64.eri.shared.share.ShareMessage
import io.github.enricof64.eri.shared.share.SharePayload
import io.github.enricof64.eri.shared.share.humanSize
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/*
 * «Condividi con ERI» sheet, without Android: the state it draws, what it asks of the platform ([ShareSheetActions]) and
 * the sheet itself. The Android Activity reads the Intent and owns the view model; another platform can host the same
 * sheet over its own share entry point.
 */

/** A line of the quick actions' answer. */
data class ShareResult(val text: String, val isError: Boolean = false)

data class ShareSheetUi(
    val payload: SharePayload,
    val profiles: List<Profile> = emptyList(),
    val profileId: String? = null,
    val agents: List<SuggestedAgent> = emptyList(),
    val agentsLoading: Boolean = false,
    /** The agent of the Direct Share shortcut used (pre-selected). */
    val preselected: String? = null,
    val busy: Boolean = false,
    val results: List<ShareResult> = emptyList(),
    val confirm: ServerConfirm? = null,
    /** The chat request is ready: the Activity opens the chat. */
    val openChat: Boolean = false,
    /** SPEC §165: the person's most recent writable personal conversation («Continua l'ultima»). */
    val lastChat: HistoryConversation? = null,
    /** «Chiedi a ERI» continues [lastChat] instead of starting a new conversation (default: new). */
    val continueLast: Boolean = false,
)

/** What the sheet asks of the platform: the quick actions, the chat hand-over, the profile switch. */
interface ShareSheetActions {
    fun selectProfile(id: String)
    fun setContinueLast(on: Boolean)
    /** «Chiedi a ERI» / an agent: a new chat (or the last one) with the content; the platform opens it once [ShareSheetUi.openChat]. */
    fun openChat(d: ShareDestination, prompt: String)
    /** «Salva nel Second Brain» / «Aggiungi come attività», answered inside the sheet. */
    fun quick(d: ShareDestination, note: String)
    fun answer(yes: Boolean)
}

@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
fun ShareSheet(s: ShareSheetUi, actions: ShareSheetActions, onClose: () -> Unit, onOpenChat: () -> Unit) {
    val sheet = rememberModalBottomSheetState(skipPartiallyExpanded = true)
    var prompt by rememberSaveable { mutableStateOf("") }
    val p = s.payload
    LaunchedEffect(s.openChat) { if (s.openChat) onOpenChat() }
    if (s.openChat) return

    ModalBottomSheet(onDismissRequest = onClose, sheetState = sheet, containerColor = MaterialTheme.colorScheme.surfaceContainerLow) {
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).navigationBarsPadding().imePadding()
                .padding(horizontal = Space.xl).padding(bottom = Space.lg),
        ) {
            Text(stringResource(Res.string.share_title, assistantLabel()), style = MaterialTheme.typography.titleLarge)
            Text(ShareMessage.summary(p), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            Spacer(Modifier.height(Space.md))

            if (p.isEmpty) {
                Text(stringResource(Res.string.share_nothing), color = MaterialTheme.colorScheme.error)
                TextButton(onClick = onClose) { Text(stringResource(Res.string.share_close)) }
                return@Column
            }
            if (s.profileId == null) {
                Text(stringResource(Res.string.share_no_profile), color = MaterialTheme.colorScheme.error)
                TextButton(onClick = onClose) { Text(stringResource(Res.string.share_close)) }
                return@Column
            }

            // preview
            p.files.forEach { f -> FileLine(f) }
            p.rejected.forEach { r ->
                Text(stringResource(Res.string.share_rejected, r.name, r.reason), style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.error)
            }
            p.text?.let { t ->
                Surface(color = MaterialTheme.colorScheme.surfaceContainer, shape = MaterialTheme.shapes.medium,
                    modifier = Modifier.fillMaxWidth().padding(vertical = Space.xs)) {
                    Row(Modifier.padding(Space.md), verticalAlignment = Alignment.Top) {
                        Icon(if (p.url != null) Icons.Rounded.Link else Icons.Rounded.Description, null)
                        Spacer(Modifier.width(Space.sm))
                        Text(t, maxLines = 3, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodyMedium)
                    }
                }
            }

            // profiles (several accounts on this phone)
            if (s.profiles.size > 1) {
                Spacer(Modifier.height(Space.sm))
                FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                    s.profiles.forEach { pr ->
                        FilterChip(selected = pr.id == s.profileId, onClick = { actions.selectProfile(pr.id) }, enabled = !s.busy,
                            label = { Text(pr.displayName ?: pr.name, maxLines = 1) })
                    }
                }
            }

            OutlinedTextField(
                value = prompt, onValueChange = { prompt = it }, enabled = !s.busy, maxLines = 4,
                placeholder = { Text(stringResource(Res.string.share_prompt_hint)) },
                modifier = Modifier.fillMaxWidth().padding(top = Space.sm),
            )

            // destinations: SPEC §165 — a new conversation (default) or the last one
            s.lastChat?.let { last ->
                Spacer(Modifier.height(Space.sm))
                FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                    FilterChip(selected = !s.continueLast, onClick = { actions.setContinueLast(false) }, enabled = !s.busy,
                        label = { Text(stringResource(Res.string.share_new_chat)) })
                    FilterChip(selected = s.continueLast, onClick = { actions.setContinueLast(true) }, enabled = !s.busy,
                        label = {
                            Text(stringResource(Res.string.share_continue_chat, last.title.ifBlank { stringResource(Res.string.share_untitled_chat) }),
                                maxLines = 1, overflow = TextOverflow.Ellipsis)
                        })
                }
            }
            Spacer(Modifier.height(Space.md))
            Button(onClick = { actions.openChat(ShareDestination.AskEri, prompt) }, enabled = !s.busy, modifier = Modifier.fillMaxWidth()) {
                Icon(Icons.Rounded.AutoAwesome, null)
                Spacer(Modifier.width(Space.sm))
                Text(stringResource(Res.string.share_ask_eri, assistantLabel()))
            }
            if (s.agentsLoading) LinearProgressIndicator(Modifier.fillMaxWidth().padding(top = Space.sm))
            if (s.agents.isNotEmpty()) {
                Text(stringResource(Res.string.share_agents), style = MaterialTheme.typography.labelLarge,
                    color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = Space.md, bottom = Space.xs))
                FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                    s.agents.forEach { sa -> AgentChip(sa.agent, sa.hinted, enabled = !s.busy) { actions.openChat(ShareDestination.Agent(sa.agent.id), prompt) } }
                }
            }
            Text(stringResource(Res.string.share_quick), style = MaterialTheme.typography.labelLarge,
                color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = Space.md, bottom = Space.xs))
            Row(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                OutlinedButton(onClick = { actions.quick(ShareDestination.SaveToBrain, prompt) }, enabled = !s.busy, modifier = Modifier.weight(1f)) {
                    Icon(Icons.Rounded.Psychology, null)
                    Spacer(Modifier.width(Space.xs))
                    Text(stringResource(Res.string.share_save_brain), maxLines = 2)
                }
                OutlinedButton(onClick = { actions.quick(ShareDestination.AddTask, prompt) }, enabled = !s.busy, modifier = Modifier.weight(1f)) {
                    Icon(Icons.Rounded.AddTask, null)
                    Spacer(Modifier.width(Space.xs))
                    Text(stringResource(Res.string.share_add_task), maxLines = 2)
                }
            }

            if (s.busy) LinearProgressIndicator(Modifier.fillMaxWidth().padding(top = Space.md))
            s.results.forEach { r ->
                Text(r.text, color = if (r.isError) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface,
                    style = MaterialTheme.typography.bodyMedium, modifier = Modifier.padding(top = Space.sm))
            }
            s.confirm?.let { c ->
                Surface(color = MaterialTheme.colorScheme.secondaryContainer, shape = MaterialTheme.shapes.large,
                    modifier = Modifier.fillMaxWidth().padding(top = Space.md)) {
                    Column(Modifier.padding(Space.lg)) {
                        Text(c.text.ifBlank { stringResource(Res.string.share_confirm_default) }, style = MaterialTheme.typography.bodyMedium)
                        Row(horizontalArrangement = Arrangement.spacedBy(Space.sm), modifier = Modifier.padding(top = Space.sm)) {
                            Button(onClick = { actions.answer(true) }, enabled = !s.busy) { Text(stringResource(Res.string.share_confirm_yes)) }
                            OutlinedButton(onClick = { actions.answer(false) }, enabled = !s.busy) { Text(stringResource(Res.string.share_confirm_no)) }
                        }
                    }
                }
            }
            if (s.results.isNotEmpty() && !s.busy) {
                TextButton(onClick = onClose, modifier = Modifier.align(Alignment.End)) { Text(stringResource(Res.string.share_done)) }
            }
        }
    }
}

@Composable
private fun AgentChip(a: ChatAgent, hinted: Boolean, enabled: Boolean, onClick: () -> Unit) {
    AssistChip(
        onClick = onClick, enabled = enabled,
        label = { Text(listOfNotNull(a.emoji?.takeIf { it.isNotBlank() }, a.name).joinToString(" ") + if (hinted) " ★" else "", maxLines = 1) },
    )
}

@Composable
private fun FileLine(f: ShareFile) {
    Row(Modifier.fillMaxWidth().padding(vertical = Space.xs), verticalAlignment = Alignment.CenterVertically) {
        Icon(
            when {
                f.kind == FileKind.IMAGE -> Icons.Rounded.Image
                f.kind == FileKind.PDF -> Icons.Rounded.PictureAsPdf
                f.mime.startsWith("audio/") -> Icons.Rounded.MusicNote
                f.kind == FileKind.TEXT -> Icons.Rounded.Description
                else -> Icons.Rounded.AttachFile
            },
            null,
        )
        Spacer(Modifier.width(Space.md))
        Column(Modifier.weight(1f)) {
            Text(f.name, maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodyMedium)
            Text(listOfNotNull(f.size?.let { humanSize(it) }, f.mime).joinToString(" · "), maxLines = 1,
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}
