// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui.secretcard

import io.github.enricof64.eri.ui.theme.assistantLabel
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.retry
import io.github.enricof64.eri.chatui.resources.secret_card_attempt
import io.github.enricof64.eri.chatui.resources.secret_card_cancel
import io.github.enricof64.eri.chatui.resources.secret_card_docs
import io.github.enricof64.eri.chatui.resources.secret_card_error
import io.github.enricof64.eri.chatui.resources.secret_card_expired
import io.github.enricof64.eri.chatui.resources.secret_card_link
import io.github.enricof64.eri.chatui.resources.secret_card_load_failed
import io.github.enricof64.eri.chatui.resources.secret_card_note
import io.github.enricof64.eri.chatui.resources.secret_card_password
import io.github.enricof64.eri.chatui.resources.secret_card_readonly
import io.github.enricof64.eri.chatui.resources.secret_card_reveal_once
import io.github.enricof64.eri.chatui.resources.secret_card_save
import io.github.enricof64.eri.chatui.resources.secret_card_stored_hint
import io.github.enricof64.eri.chatui.resources.secret_card_title_share_password
import io.github.enricof64.eri.chatui.resources.secret_card_title_share_result
import io.github.enricof64.eri.chatui.resources.secret_outcome_auth_failed
import io.github.enricof64.eri.chatui.resources.secret_outcome_blocked
import io.github.enricof64.eri.chatui.resources.secret_outcome_cancelled
import io.github.enricof64.eri.chatui.resources.secret_outcome_connected
import io.github.enricof64.eri.chatui.resources.secret_outcome_connected_count
import io.github.enricof64.eri.chatui.resources.secret_outcome_failed
import io.github.enricof64.eri.chatui.resources.secret_outcome_saved_unverified
import io.github.enricof64.eri.chatui.resources.secret_outcome_stored
import io.github.enricof64.eri.chatui.resources.secret_outcome_timeout
import io.github.enricof64.eri.chatui.resources.secret_outcome_unreachable
import io.github.enricof64.eri.chatui.resources.secret_outcome_wrong_url
import io.github.enricof64.eri.shared.secretcard.SecretCardWire
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.stringResource

/** The card of a message, or nothing when the host has no registry or the reference is malformed. */
@Composable
fun SecretCardSlotView(wire: SecretCardWire, modifier: Modifier = Modifier) {
    val reg = LocalSecretCards.current ?: return
    if (!wire.valid || !wire.drawable) return
    LaunchedEffect(wire.id) { reg.ensure(wire) }
    when (val s = reg.slot(wire.id)) {
        is SecretCardSlot.Ready -> SecretCardPanel(s.controller, modifier)
        SecretCardSlot.Failed -> Surface(modifier.fillMaxWidth(), shape = MaterialTheme.shapes.large, tonalElevation = 1.dp) {
            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(stringResource(Res.string.secret_card_load_failed), style = MaterialTheme.typography.bodyMedium)
                val scope = rememberCoroutineScope()
                OutlinedButton(onClick = { scope.launch { reg.ensure(wire) } }) { Text(stringResource(Res.string.retry)) }
            }
        }
        else -> Surface(modifier.fillMaxWidth(), shape = MaterialTheme.shapes.large, tonalElevation = 1.dp) {
            Row(Modifier.padding(16.dp)) { CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp) }
        }
    }
}

@Composable
fun SecretCardPanel(c: SecretCardController, modifier: Modifier = Modifier) {
    val secure = LocalSecureScreen.current
    // the screen stays out of screenshots and the recents thumbnail while a card is on it; nothing typed outlives the card
    DisposableEffect(c) {
        secure?.acquire()
        onDispose { secure?.release(); c.wipe() }
    }
    val scope = rememberCoroutineScope()
    val view = c.view
    val title = when (c.wire.kind) {
        SecretCardWire.KIND_SHARE_PASSWORD -> stringResource(Res.string.secret_card_title_share_password)
        SecretCardWire.KIND_SHARE_RESULT -> stringResource(Res.string.secret_card_title_share_result)
        else -> view.label
    }
    Surface(modifier.fillMaxWidth(), shape = MaterialTheme.shapes.large, tonalElevation = 1.dp) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(title, style = MaterialTheme.typography.titleSmall)
            if (c.wire.kind == SecretCardWire.KIND_SHARE_RESULT) {
                c.reveal?.let { r ->
                    // shown to the person once, never to the model: selectable so it can be copied
                    SelectionContainer {
                        Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                            Text(stringResource(Res.string.secret_card_link), style = MaterialTheme.typography.labelMedium)
                            Text(r.link, style = MaterialTheme.typography.bodyMedium)
                            if (r.password.isNotEmpty()) {
                                Text(stringResource(Res.string.secret_card_password), style = MaterialTheme.typography.labelMedium)
                                Text(r.password, style = MaterialTheme.typography.bodyMedium)
                            }
                        }
                    }
                    Text(stringResource(Res.string.secret_card_reveal_once), style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
                return@Column
            }
            when (view.phase) {
                SecretCardPhase.EXPIRED -> Text(stringResource(Res.string.secret_card_expired, assistantLabel()), style = MaterialTheme.typography.bodyMedium)
                SecretCardPhase.READONLY -> Text(stringResource(Res.string.secret_card_readonly), style = MaterialTheme.typography.bodyMedium)
                else -> Unit
            }
            val editable = view.phase == SecretCardPhase.OPEN || view.phase == SecretCardPhase.SAVING
            if (editable) {
                view.fields.forEach { f ->
                    val kind = when {
                        f.secret || f.type == "secret" || f.type == "password" -> KeyboardType.Password
                        f.type == "url" -> KeyboardType.Uri
                        f.type == "number" || f.type == "int" || f.type == "port" -> KeyboardType.Number
                        else -> KeyboardType.Text
                    }
                    OutlinedTextField(
                        value = c.value(f.key),
                        onValueChange = { c.type(f.key, it) },
                        label = { Text(f.label.ifBlank { f.key } + if (f.required) " *" else "") },
                        placeholder = if (f.placeholder.isNotBlank()) { { Text(f.placeholder) } } else null,
                        supportingText = when {
                            f.help.isNotBlank() -> { { Text(f.help) } }
                            f.secret && f.isSet -> { { Text(stringResource(Res.string.secret_card_stored_hint)) } }
                            else -> null
                        },
                        singleLine = true,
                        enabled = !c.busy,
                        visualTransformation = if (f.secret) PasswordVisualTransformation() else VisualTransformation.None,
                        keyboardOptions = KeyboardOptions(keyboardType = kind),
                        modifier = Modifier.fillMaxWidth(),
                    )
                }
                Text(stringResource(Res.string.secret_card_note, assistantLabel()), style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
                if (view.tries > 0) Text(stringResource(Res.string.secret_card_attempt, view.tries + 1, view.maxTries),
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            view.outcome?.let { o -> outcomeText(o)?.let { Text(it, style = MaterialTheme.typography.bodyMedium) } }
            if (c.failed) Text(stringResource(Res.string.secret_card_error), color = MaterialTheme.colorScheme.error,
                style = MaterialTheme.typography.bodyMedium)
            if (editable) {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                    FilledTonalButton(onClick = { scope.launch { c.save() } }, enabled = c.canSave) {
                        Text(stringResource(Res.string.secret_card_save))
                    }
                    OutlinedButton(onClick = { scope.launch { c.cancel() } }, enabled = !c.busy) {
                        Text(stringResource(Res.string.secret_card_cancel))
                    }
                    if (c.busy) CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp)
                }
                safeDocsUrl(view.docs)?.let { url ->
                    val uri = LocalUriHandler.current
                    TextButton(onClick = { runCatching { uri.openUri(url) } }) { Text(stringResource(Res.string.secret_card_docs)) }
                }
            }
        }
    }
}

@Composable
private fun outcomeText(o: SecretOutcome): String? {
    val n = o.count
    return when (o.key) {
        "connected" -> if (n != null) stringResource(Res.string.secret_outcome_connected_count, n) else stringResource(Res.string.secret_outcome_connected)
        "auth_failed" -> stringResource(Res.string.secret_outcome_auth_failed)
        "unreachable" -> stringResource(Res.string.secret_outcome_unreachable)
        "wrong_url" -> stringResource(Res.string.secret_outcome_wrong_url)
        "blocked" -> stringResource(Res.string.secret_outcome_blocked)
        "timeout" -> stringResource(Res.string.secret_outcome_timeout)
        "failed" -> stringResource(Res.string.secret_outcome_failed)
        "saved_unverified" -> stringResource(Res.string.secret_outcome_saved_unverified)
        "cancelled" -> stringResource(Res.string.secret_outcome_cancelled)
        "stored" -> stringResource(Res.string.secret_outcome_stored)
        else -> null
    }
}
