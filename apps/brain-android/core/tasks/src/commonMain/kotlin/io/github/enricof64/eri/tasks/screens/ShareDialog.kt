package io.github.enricof64.eri.tasks.screens

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.tasks.data.LocalList
import io.github.enricof64.eri.tasks.data.Shares
import io.github.enricof64.eri.tasks.data.TasksApi
import io.github.enricof64.eri.tasks.resources.Res
import io.github.enricof64.eri.tasks.resources.*
import io.github.enricof64.eri.ui.theme.BrainTheme
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.stringResource

/**
 * Who else of this server sees one of MY lists, read-only or editing (as Android's `ShareDialog`): a switch per person, a
 * second one for «can edit», and the reason when somebody cannot be added. The list is read from and written to the
 * server, so it needs the connection; [onDone] runs when the dialog closes (the caller syncs).
 */
@Composable
internal fun ShareListDialog(api: (suspend () -> TasksApi)?, list: LocalList, onDone: () -> Unit) {
    val c = BrainTheme.colors
    val scope = rememberCoroutineScope()
    var shares by remember { mutableStateOf<Shares?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    val unsupported = stringResource(Res.string.share_unsupported)
    val failed = stringResource(Res.string.share_failed, "%s")
    fun fail(e: Exception) {
        error = if ((e as? BrainApiException)?.status == 501) unsupported else failed.replace("%s", (e as? BrainApiException)?.message ?: e.message ?: "?")
    }
    suspend fun load() {
        try {
            shares = api?.invoke()?.shares(list.id)
            error = null
        } catch (e: Exception) {
            fail(e)
        }
    }
    LaunchedEffect(list.id) { load() }
    AlertDialog(
        onDismissRequest = onDone,
        title = { Text(stringResource(Res.string.share_title, list.name)) },
        text = {
            Column(Modifier.heightIn(max = 460.dp).verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                error?.let { Text(it, color = c.rose) }
                val s = shares
                if (s == null && error == null) CircularProgressIndicator(Modifier.size(24.dp))
                if (s != null && s.people.isEmpty()) Text(stringResource(Res.string.share_nobody))
                s?.people?.forEach { p ->
                    val name = p.displayName.ifBlank { p.userId }
                    val cur = s.shares.firstOrNull { it.userId == p.userId }
                    val pending = s.pending.any { it.userId == p.userId }
                    Column {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(name, Modifier.weight(1f))
                            // not linked yet: shared as soon as they link a task store (pending)
                            Switch(checked = cur != null || pending, enabled = p.shareable || !p.linked, onCheckedChange = { on ->
                                scope.launch {
                                    try {
                                        val a = api?.invoke() ?: return@launch
                                        if (on) a.share(list.id, p.userId, write = true, whenLinked = !p.linked) else a.unshare(list.id, p.userId)
                                        load()
                                    } catch (e: Exception) { fail(e) }
                                }
                            })
                        }
                        if (pending) Text(stringResource(Res.string.share_pending, name), color = c.t3)
                        else if (!p.shareable) Text(stringResource(Res.string.share_not_possible, name), color = c.t3)
                        if (cur != null) Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(stringResource(Res.string.share_can_edit), Modifier.weight(1f), color = c.t2)
                            Switch(checked = cur.write, onCheckedChange = { w ->
                                scope.launch {
                                    try { api?.invoke()?.share(list.id, p.userId, write = w); load() } catch (e: Exception) { fail(e) }
                                }
                            })
                        }
                    }
                }
            }
        },
        confirmButton = { TextButton(onClick = onDone) { Text(stringResource(Res.string.ok)) } },
    )
}
