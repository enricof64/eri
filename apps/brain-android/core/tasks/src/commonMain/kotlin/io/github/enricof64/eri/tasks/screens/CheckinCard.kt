// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.screens

import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.size
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.tasks.data.CheckinInfo
import io.github.enricof64.eri.tasks.data.TasksApi
import io.github.enricof64.eri.tasks.resources.Res
import io.github.enricof64.eri.tasks.resources.*
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.stringResource

/**
 * The card a check-in notification opens (SPEC §792): the question and the same three answers as the notification's buttons.
 * Loaded from the server by id; an answered or unknown check-in says so instead of offering buttons.
 */
@Composable
fun CheckinCard(id: String, api: (suspend () -> TasksApi?)?, onClose: () -> Unit) {
    var info by remember(id) { mutableStateOf<CheckinInfo?>(null) }
    var failed by remember(id) { mutableStateOf(false) }
    var busy by remember(id) { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    LaunchedEffect(id) {
        try { info = api?.invoke()?.checkin(id); failed = info == null } catch (e: CancellationException) { throw e } catch (_: Exception) { failed = true }
    }
    fun answer(a: String) {
        busy = true
        scope.launch {
            try { api?.invoke()?.answerCheckin(id, a); onClose() } catch (e: CancellationException) { throw e } catch (_: Exception) { failed = true; busy = false }
        }
    }
    val c = info
    AlertDialog(
        onDismissRequest = onClose,
        title = { Text(stringResource(Res.string.checkin_title)) },
        text = {
            when {
                failed -> Text(stringResource(Res.string.checkin_failed), color = MaterialTheme.colorScheme.error)
                c == null -> CircularProgressIndicator(Modifier.size(24.dp))
                else -> Text(c.text.ifBlank { stringResource(Res.string.checkin_title) } +
                    if (!c.open) "\n\n" + stringResource(Res.string.checkin_done) else "")
            }
        },
        confirmButton = {
            if (c != null && c.open && !busy) Row {
                TextButton(onClick = { answer("no") }) { Text(stringResource(Res.string.checkin_no)) }
                TextButton(onClick = { answer("snooze") }) { Text(stringResource(Res.string.checkin_snooze)) }
                TextButton(onClick = { answer("yes") }) { Text(stringResource(Res.string.checkin_yes)) }
            }
        },
        dismissButton = { TextButton(onClick = onClose) { Text(stringResource(Res.string.checkin_close)) } },
    )
}
