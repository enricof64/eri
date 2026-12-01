// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.code.CodeSource
import io.github.enricof64.eri.chat.code.SessionBoardCard
import io.github.enricof64.eri.chat.code.SessionBoardHeader
import io.github.enricof64.eri.chat.code.SessionBoardOps
import io.github.enricof64.eri.chat.code.SessionBoardSource
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.kanban.BoardCard
import io.github.enricof64.eri.kanban.BoardController
import io.github.enricof64.eri.kanban.BoardView
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.intOrNull
import org.jetbrains.compose.resources.stringResource

/**
 * «Bacheca» of an ERI Code session (SPEC §779.5): the shared board component with the agent's own cards, a bar with the
 * person's controls (▶ run, pause, stop, review each, sub-agents, save as…) and a sheet per card (retry, skip, approve,
 * delegate with its preview). Nothing here starts a card but the ▶; the server decides every op.
 */
@Composable
fun SessionBoardPane(source: CodeSource, sessionId: String, modifier: Modifier = Modifier) {
    val scope = rememberCoroutineScope()
    val labels = mapOf(
        "todo" to stringResource(Res.string.board_col_todo), "doing" to stringResource(Res.string.board_col_doing),
        "verify" to stringResource(Res.string.board_col_verify), "done" to stringResource(Res.string.board_col_done),
        "blocked" to stringResource(Res.string.board_col_blocked),
    )
    var header by remember(sessionId) { mutableStateOf(SessionBoardHeader()) }
    var details by remember(sessionId) { mutableStateOf<List<SessionBoardCard>>(emptyList()) }
    var open by remember(sessionId) { mutableStateOf<String?>(null) }
    var delegating by remember(sessionId) { mutableStateOf<String?>(null) }
    var saving by remember(sessionId) { mutableStateOf(false) }
    var error by remember(sessionId) { mutableStateOf<String?>(null) }
    val boardSource = remember(sessionId, labels.values.toList()) {
        SessionBoardSource(labels, { source.board(sessionId) }, { rev, ops -> source.boardOps(sessionId, rev, ops) }) { h, d -> header = h; details = d }
    }
    val controller = remember(boardSource) { BoardController(boardSource, scope) }
    fun send(op: JsonObject) = scope.launch {
        try { boardSource.op(op); error = null } catch (e: Exception) { error = e.message }
        controller.reload()
    }
    Column(modifier.fillMaxSize()) {
        BoardBar(header, onOp = ::send, onSave = { saving = true })
        error?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error, modifier = Modifier.padding(horizontal = 16.dp)) }
        BoardView(controller, onOpenCard = { c: BoardCard -> open = c.id }, modifier = Modifier.weight(1f),
            unavailable = { Text(stringResource(Res.string.board_unavailable), modifier = Modifier.padding(16.dp)) })
    }
    open?.let { id ->
        details.firstOrNull { it.id == id }?.let { d ->
            CardSheet(d, header.children, onClose = { open = null }, onOp = { op -> send(op); open = null }, onDelegate = { delegating = id; open = null })
        }
    }
    delegating?.let { id ->
        DelegateDialog(source, sessionId, header, id, onDone = { op -> delegating = null; if (op != null) send(op) })
    }
    if (saving) SaveDialog(source, sessionId, onClose = { saving = false })
}

private fun stateLabel(s: String): org.jetbrains.compose.resources.StringResource = when (s) {
    "running" -> Res.string.board_state_running
    "paused" -> Res.string.board_state_paused
    "done" -> Res.string.board_state_done
    else -> Res.string.board_state_idle
}

@Composable
private fun BoardBar(h: SessionBoardHeader, onOp: (JsonObject) -> Unit, onSave: () -> Unit) {
    Column(Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 6.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text(stringResource(stateLabel(h.state)), style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.onSurfaceVariant)
        Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
            when (h.state) {
                "running" -> {
                    TextButton(onClick = { onOp(SessionBoardOps.simple("pause")) }) { Text(stringResource(Res.string.board_pause)) }
                    TextButton(onClick = { onOp(SessionBoardOps.simple("pause", "now" to JsonPrimitive(true))) }) { Text(stringResource(Res.string.board_pause_now)) }
                    // the writer and any children (F3) each have their own stop: it aborts only that card
                    h.doing.forEach { (id, n) -> TextButton(onClick = { onOp(SessionBoardOps.card("stop", id)) }) { Text(stringResource(Res.string.board_stop_n, n)) } }
                }
                "paused" -> TextButton(onClick = { onOp(SessionBoardOps.simple("resume")) }) { Text(stringResource(Res.string.board_resume)) }
                else -> TextButton(onClick = { onOp(SessionBoardOps.simple("run")) }) { Text(stringResource(Res.string.board_run)) }
            }
            TextButton(onClick = { onOp(SessionBoardOps.simple("review_each", "on" to JsonPrimitive(!h.reviewEach))) }) {
                Text((if (h.reviewEach) "✓ " else "") + stringResource(Res.string.board_review_each))
            }
            // opt-in, off by default: the person turns it on, with its cap (default 2)
            TextButton(onClick = { onOp(SessionBoardOps.subagents(!h.subagentsOn, h.subagentsCap)) }) {
                Text(if (h.subagentsOn) stringResource(Res.string.board_subagents_on, h.subagentsCap) else stringResource(Res.string.board_subagents_off))
            }
            TextButton(onClick = onSave) { Text(stringResource(Res.string.board_save_as)) }
        }
    }
}

@Composable
private fun CardSheet(d: SessionBoardCard, children: Boolean, onClose: () -> Unit, onOp: (JsonObject) -> Unit, onDelegate: () -> Unit) {
    AlertDialog(
        onDismissRequest = onClose,
        title = { Text("#${d.n} ${d.title}") },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(stringResource(Res.string.board_prompt), style = MaterialTheme.typography.labelLarge)
                Text(d.prompt, style = MaterialTheme.typography.bodySmall)
                if (d.blockedReason.isNotBlank()) Text(stringResource(Res.string.board_blocked_why, d.blockedReason + ": " + d.blockedText), color = MaterialTheme.colorScheme.error)
                if (d.result.isNotBlank()) { Text(stringResource(Res.string.board_result), style = MaterialTheme.typography.labelLarge); Text(d.result, style = MaterialTheme.typography.bodySmall) }
                if (d.steps.isNotEmpty()) { Text(stringResource(Res.string.board_last_steps), style = MaterialTheme.typography.labelLarge); d.steps.forEach { Text("• $it", style = MaterialTheme.typography.bodySmall) } }
                if (d.files.isNotEmpty()) { Text(stringResource(Res.string.board_files), style = MaterialTheme.typography.labelLarge); d.files.forEach { Text(it, style = MaterialTheme.typography.bodySmall) } }
            }
        },
        confirmButton = {
            Row(Modifier.horizontalScroll(rememberScrollState())) {
                when (d.column) {
                    "todo" -> {
                        TextButton(onClick = { onOp(SessionBoardOps.card("run", d.id)) }) { Text(stringResource(Res.string.board_run_card)) }
                        if (children) TextButton(onClick = { onOp(SessionBoardOps.parallel(d.id, !d.parallelOk)) }) {
                            Text(stringResource(if (d.parallelOk) Res.string.board_parallel_on else Res.string.board_parallel_off))
                        }
                        TextButton(onClick = onDelegate) { Text(stringResource(Res.string.board_delegate)) }
                        TextButton(onClick = { onOp(SessionBoardOps.card("skip", d.id)) }) { Text(stringResource(Res.string.board_skip)) }
                    }
                    "blocked" -> {
                        TextButton(onClick = { onOp(SessionBoardOps.card("retry", d.id)) }) { Text(stringResource(Res.string.board_retry)) }
                        TextButton(onClick = { onOp(SessionBoardOps.card("skip", d.id)) }) { Text(stringResource(Res.string.board_skip)) }
                    }
                    "verify" -> TextButton(onClick = { onOp(SessionBoardOps.card("approve", d.id)) }) { Text(stringResource(Res.string.board_approve)) }
                    "doing" -> TextButton(onClick = { onOp(SessionBoardOps.card("stop", d.id)) }) { Text(stringResource(Res.string.board_stop)) }
                }
                TextButton(onClick = onClose) { Text(stringResource(Res.string.board_close)) }
            }
        },
    )
}

/** Delegation (§779.6): the preview of what leaves comes BEFORE the op; the server refuses without the confirmation. */
@Composable
private fun DelegateDialog(source: CodeSource, sessionId: String, h: SessionBoardHeader, card: String, onDone: (JsonObject?) -> Unit) {
    val scope = rememberCoroutineScope()
    var picked by remember { mutableStateOf<String?>(null) }
    var preview by remember { mutableStateOf<JsonObject?>(null) }
    val others = h.models.filter { !it.current }
    LaunchedEffect(picked) {
        preview = null
        val to = picked ?: return@LaunchedEffect
        preview = try { source.boardPreview(sessionId, card, to) } catch (e: Exception) { null }
    }
    val where = (preview?.get("where") as? JsonPrimitive)?.contentOrNull
    val provider = (preview?.get("provider") as? JsonPrimitive)?.contentOrNull.orEmpty()
    val tokens = (preview?.get("tokens_estimate") as? JsonPrimitive)?.intOrNull ?: 0
    val needsPreview = (preview?.get("needs_preview") as? JsonPrimitive)?.booleanOrNull ?: false
    val needsSwap = (preview?.get("needs_swap") as? JsonPrimitive)?.booleanOrNull ?: false
    val cleanAvailable = (preview?.get("clean_available") as? JsonPrimitive)?.booleanOrNull ?: false
    val privateNeedsClean = (preview?.get("private_needs_clean") as? JsonPrimitive)?.booleanOrNull ?: false
    var cleanPicked by remember(picked) { mutableStateOf(false) }
    val clean = cleanAvailable && (privateNeedsClean || cleanPicked)       // a private session can only go as a clean packet
    val packet = (preview?.get("packet") as? JsonPrimitive)?.contentOrNull.orEmpty()
    AlertDialog(
        onDismissRequest = { onDone(null) },
        title = { Text(stringResource(Res.string.board_delegate_title)) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                if (others.isEmpty()) Text(stringResource(Res.string.board_no_models))
                TextButton(onClick = { onDone(SessionBoardOps.delegate(card, null, false, false)) }) { Text(stringResource(Res.string.board_delegate_here)) }
                others.forEach { m ->
                    val blocked = m.cloud && h.private && !h.children
                    TextButton(enabled = !blocked, onClick = { picked = m.id }) { Text(m.id + if (m.cloud) "  ☁" else "") }
                }
                if (h.private && !h.children && others.any { it.cloud }) Text(stringResource(Res.string.board_delegate_private), style = MaterialTheme.typography.bodySmall)
                if (where == "api") Text(stringResource(Res.string.board_delegate_api, provider, tokens), style = MaterialTheme.typography.bodySmall)
                (preview?.get("price") as? JsonObject)?.let { pr ->
                    val amount = (pr["amount"] as? JsonPrimitive)?.contentOrNull.orEmpty()
                    val cur = (pr["currency"] as? JsonPrimitive)?.contentOrNull.orEmpty()
                    if (amount.isNotBlank()) Text(stringResource(Res.string.board_delegate_price, amount, cur), style = MaterialTheme.typography.bodySmall)
                }
                if (where == "server") Text(stringResource(Res.string.board_delegate_server), style = MaterialTheme.typography.bodySmall)
                if (cleanAvailable && !privateNeedsClean) TextButton(onClick = { cleanPicked = !cleanPicked }) {
                    Text((if (cleanPicked) "✓ " else "") + stringResource(Res.string.board_delegate_clean))
                }
                if (privateNeedsClean && !cleanAvailable) Text(stringResource(Res.string.board_delegate_private), style = MaterialTheme.typography.bodySmall)
                // what is shown is what leaves: the clean packet is the exact text the child is sent
                if (clean) {
                    Text(stringResource(Res.string.board_delegate_packet), style = MaterialTheme.typography.labelLarge)
                    Text(packet, style = MaterialTheme.typography.bodySmall)
                } else (preview?.get("prompt") as? JsonPrimitive)?.contentOrNull?.let { Text(it.take(600), style = MaterialTheme.typography.bodySmall) }
            }
        },
        confirmButton = {
            TextButton(enabled = picked != null && preview != null && !(privateNeedsClean && !cleanAvailable), onClick = {
                onDone(SessionBoardOps.delegate(card, picked, confirm = needsPreview || where == "api", confirmSwap = needsSwap, clean = clean))
            }) {
                Text(stringResource(Res.string.board_delegate_confirm))
            }
        },
        dismissButton = { TextButton(onClick = { onDone(null) }) { Text(stringResource(Res.string.board_cancel)) } },
    )
}

/** «Salva come…» (§779.7): the preview first (what, where), then the write; the board stays as it is. */
@Composable
private fun SaveDialog(source: CodeSource, sessionId: String, onClose: () -> Unit) {
    val scope = rememberCoroutineScope()
    var target by remember { mutableStateOf<String?>(null) }
    var preview by remember { mutableStateOf<JsonObject?>(null) }
    var saved by remember { mutableStateOf<Int?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(target) {
        preview = null
        val t = target ?: return@LaunchedEffect
        try { preview = (source.boardExport(sessionId, t, preview = true, confirmed = false)["preview"] as? JsonObject) } catch (e: Exception) { error = e.message }
    }
    val count = (preview?.get("count") as? JsonPrimitive)?.intOrNull ?: 0
    val where = (preview?.get("where") as? JsonPrimitive)?.contentOrNull.orEmpty()
    AlertDialog(
        onDismissRequest = onClose,
        title = { Text(stringResource(Res.string.board_save_as)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                TextButton(onClick = { target = "task" }) { Text(stringResource(Res.string.board_save_tasks)) }
                TextButton(onClick = { target = "project" }) { Text(stringResource(Res.string.board_save_project)) }
                if (preview != null) Text(stringResource(Res.string.board_save_preview, count, where), style = MaterialTheme.typography.bodySmall)
                saved?.let { Text(stringResource(Res.string.board_saved, it)) }
                error?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
            }
        },
        confirmButton = {
            TextButton(enabled = preview != null && saved == null, onClick = {
                val t = target ?: return@TextButton
                scope.launch {
                    try { saved = (source.boardExport(sessionId, t, preview = false, confirmed = true)["written"] as? JsonPrimitive)?.intOrNull ?: 0 } catch (e: Exception) { error = e.message }
                }
            }) { Text(stringResource(Res.string.board_save_as)) }
        },
        dismissButton = { TextButton(onClick = onClose) { Text(stringResource(Res.string.board_close)) } },
    )
}
