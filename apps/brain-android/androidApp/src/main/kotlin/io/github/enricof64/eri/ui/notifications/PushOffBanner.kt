// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.notifications

import android.Manifest
import android.app.Activity
import android.os.Build
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Notifications
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.R
import io.github.enricof64.eri.push.Notifier
import io.github.enricof64.eri.push.PushManager
import io.github.enricof64.eri.ui.theme.BrainTheme
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.*

/**
 * Banner shown when push is OFF, reminding the user that notifications
 * (backgrounds jobs, reminders, approvals) won't arrive without it.
 *
 * 2026-10-25: Approvals were going to old installs because users didn't realize
 * push was disabled by default.
 *
 * @param onEnable Called after the user taps "Attiva" and the enable flow completes.
 */
@Composable
fun PushOffBanner(onEnable: () -> Unit, modifier: Modifier = Modifier) {
    val context = LocalContext.current
    val activity = context as? Activity
    val askPermission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) {
            activity?.let { PushManager.enable(it) { onEnable() } }
        }
    }
    val handleEnable: () -> Unit = {
        activity?.let { a ->
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU && !Notifier.hasPermission(context)) {
                askPermission.launch(Manifest.permission.POST_NOTIFICATIONS)
            } else {
                PushManager.enable(a) { onEnable() }
            }
        }
    }

    Row(
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically,
        modifier = modifier
            .fillMaxWidth()
            .background(BrainTheme.colors.amber.copy(alpha = 0.15f))
            .padding(horizontal = 12.dp, vertical = 8.dp),
    ) {
        Row(
            horizontalArrangement = Arrangement.spacedBy(8.dp),
            verticalAlignment = Alignment.CenterVertically,
            modifier = Modifier.weight(1f),
        ) {
            Icon(
                Icons.Rounded.Notifications,
                contentDescription = null,
                tint = BrainTheme.colors.amber,
                modifier = Modifier.padding(top = 4.dp),
            )
            Text(
                stringResource(Res.string.push_off_banner),
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurface,
                textAlign = TextAlign.Start,
            )
        }
        TextButton(onClick = handleEnable, modifier = Modifier.padding(start = 8.dp)) {
            Text(
                stringResource(Res.string.push_off_enable),
                style = MaterialTheme.typography.labelSmall,
            )
        }
    }
}
