package io.github.enricof64.eri.messaggi.ui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.compose.foundation.text.KeyboardOptions
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.messaggi.domain.MessagingAccount
import io.github.enricof64.eri.messaggi.domain.RoomSource
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType

/**
 * "Nuovo messaggio" (P3 punch list point 2): pick which of Enrico's logins to start from, type a
 * number, send a `start-chat` bot command — see
 * [io.github.enricof64.eri.messaggi.data.MatrixSyncEngine.startChat] for exactly what that sends
 * and why this dialog does not try to jump straight into the new room afterwards.
 *
 * [accounts] is whatever [io.github.enricof64.eri.messaggi.domain.RoomAccumulator.accounts]
 * discovered — a bridge with no login yet (gmessages mid-pairing, verified live on 2026-11-09)
 * simply has no entry here, no special-casing needed.
 */
@Composable
fun NewChatDialog(
    accounts: List<MessagingAccount>,
    sending: Boolean,
    error: String?,
    onDismiss: () -> Unit,
    onConfirm: (MessagingAccount, String) -> Unit,
) {
    val c = BrainTheme.colors
    var selected by remember(accounts) { mutableStateOf(accounts.firstOrNull()) }
    var identifier by remember { mutableStateOf("") }

    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(R.string.new_chat)) },
        text = {
            Column {
                if (accounts.isEmpty()) {
                    Text(stringResource(R.string.new_chat_no_accounts), color = c.t3, style = BrainType.body)
                } else {
                    Text(stringResource(R.string.new_chat_pick_account), color = c.t3, style = BrainType.meta)
                    accounts.forEach { account ->
                        Row(
                            Modifier.fillMaxWidth().clickable { selected = account }.padding(vertical = 4.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            RadioButton(selected = selected?.categoryId == account.categoryId, onClick = { selected = account })
                            Text("${sourcePrefix(account.source)}${account.label}", color = c.t1, style = BrainType.body)
                        }
                    }
                    Spacer(Modifier.height(8.dp))
                    OutlinedTextField(
                        value = identifier, onValueChange = { identifier = it },
                        singleLine = true,
                        label = { Text(stringResource(R.string.new_chat_number_hint)) },
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Phone),
                        modifier = Modifier.fillMaxWidth(),
                    )
                    if (error != null) {
                        Text(error, color = c.rose, style = BrainType.meta, modifier = Modifier.padding(top = 4.dp))
                    }
                }
            }
        },
        confirmButton = {
            val account = selected
            TextButton(
                onClick = { if (account != null) onConfirm(account, identifier.trim()) },
                enabled = account != null && account.managementRoomId != null && identifier.isNotBlank() && !sending,
            ) {
                if (sending) {
                    CircularProgressIndicator(modifier = Modifier.size(16.dp), strokeWidth = 2.dp)
                } else {
                    Text(stringResource(R.string.new_chat_start))
                }
            }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.cancel)) } },
    )
}

private fun sourcePrefix(source: RoomSource): String = when (source) {
    RoomSource.WHATSAPP -> "WhatsApp "
    RoomSource.SMS_RCS -> ""
    RoomSource.OTHER -> ""
}
