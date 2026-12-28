// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Modifier
import io.github.enricof64.eri.mail.MailController
import io.github.enricof64.eri.mail.MailboxFlag
import io.github.enricof64.eri.mail.MailboxInfo
import io.github.enricof64.eri.mailui.resources.*
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.stringResource

/** True when tapping «Turn on» for [flag] can change something: the person's switch is off and the server operator released the feature. */
internal fun MailboxInfo.canTurnOn(flag: MailboxFlag): Boolean = when (flag) { MailboxFlag.WRITE -> write.canBeTurnedOn; MailboxFlag.SEND -> send.canBeTurnedOn }
internal fun MailboxInfo.isOn(flag: MailboxFlag): Boolean = when (flag) { MailboxFlag.WRITE -> canWrite; MailboxFlag.SEND -> send.enabled }

/**
 * A banner that says a switch is off and, where the person can change it, offers «Turn on». The button only opens [SwitchDialog]; the switch
 * moves only when the person confirms there.
 */
@Composable
internal fun SwitchBanner(box: MailboxInfo, flag: MailboxFlag, c: MailController, text: String) {
    val colors = BrainTheme.colors
    if (box.canTurnOn(flag)) Banner(text, colors.amber, actionLabel = stringResource(Res.string.switch_turn_on), onAction = { c.flags.request(box, flag) })
    else if (box.isOn(flag)) Banner(text + " " + stringResource(Res.string.switch_gmail_note), colors.amber)       // the switch is on but the provider still refuses: its own consent is missing
    else Banner(text + " " + stringResource(Res.string.switch_operator_off), colors.amber)
}

/** The explanation and the explicit confirmation of a switch. Draw it once near the top of a screen that offers switches. */
@Composable
internal fun SwitchDialog(inbox: io.github.enricof64.eri.mail.InboxState, c: MailController) {
    val req by c.flags.pending.collectAsState()
    val err by c.flags.error.collectAsState()
    val scope = rememberCoroutineScope()
    val box = req?.let { r -> inbox.accounts.firstOrNull { it.id == r.mailbox } }
    val r = req
    if (r != null && box != null) {
        val name = box.label.ifBlank { box.address }
        AlertDialog(
            onDismissRequest = c.flags::cancel,
            title = { Text(stringResource(if (r.flag == MailboxFlag.WRITE) Res.string.switch_write_title else Res.string.switch_send_title)) },
            text = {
                Column {
                    Text(stringResource(if (r.flag == MailboxFlag.WRITE) Res.string.switch_write_body else Res.string.switch_send_body, name), style = BrainType.body, color = BrainTheme.colors.t1)
                    if (box.provider.contains("google", true) || box.provider.contains("gmail", true))
                        Text(stringResource(Res.string.switch_gmail_note), style = BrainType.meta, color = BrainTheme.colors.t2, modifier = Modifier.padding(top = Space.sm))
                }
            },
            confirmButton = { TextButton(onClick = { scope.launch { c.flags.confirm() } }) { Text(stringResource(Res.string.switch_turn_on)) } },
            dismissButton = { TextButton(onClick = c.flags::cancel) { Text(stringResource(Res.string.switch_not_now)) } },
        )
    }
    err?.let { code ->
        AlertDialog(
            onDismissRequest = c.flags::dismissError,
            text = { Text(stringResource(Res.string.switch_failed, code), style = BrainType.body, color = BrainTheme.colors.t1) },
            confirmButton = { TextButton(onClick = c.flags::dismissError) { Text(stringResource(Res.string.action_dismiss)) } },
        )
    }
}
