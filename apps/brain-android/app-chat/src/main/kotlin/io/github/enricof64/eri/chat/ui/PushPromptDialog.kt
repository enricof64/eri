// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.ui

import android.Manifest
import android.app.Activity
import android.os.Build
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.chat.push.ChatNotifier
import io.github.enricof64.eri.chat.push.ChatPushManager
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

/**
 * First-time prompt: suggests enabling push for this profile.
 * Reuses the enable flow from NotificationsSection.
 */
@Composable
fun PushPromptDialog(onDismiss: () -> Unit, onEnable: () -> Unit) {
    val context = LocalContext.current
    val activity = context as? Activity
    val askPermission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) {
            activity?.let { ChatPushManager.enable(it) { onEnable() } }
        } else onDismiss()
    }
    val handleEnable: () -> Unit = {
        activity?.let { a ->
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU && !ChatNotifier.hasPermission(context)) {
                askPermission.launch(Manifest.permission.POST_NOTIFICATIONS)
            } else {
                ChatPushManager.enable(a) { onEnable() }
            }
        }
    }

    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(Res.string.push_prompt_title)) },
        text = { Text(stringResource(Res.string.push_prompt_body)) },
        confirmButton = {
            TextButton(onClick = handleEnable) { Text(stringResource(Res.string.push_off_enable)) }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) { Text(stringResource(Res.string.push_prompt_later)) }
        },
    )
}
