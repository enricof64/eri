// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.ui

import android.app.Activity
import android.content.Context
import android.content.ContextWrapper
import android.content.Intent
import android.net.Uri
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import android.Manifest
import android.os.Build
import io.github.enricof64.eri.phone.R
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType

/** State of one runtime permission as the person sees it. */
enum class PermState { GRANTED, NOT_GRANTED, BLOCKED }

/**
 * Pure decision: a permission that is not granted and for which Android will not show its dialog any more
 * (no rationale to show; the app asks once at start-up, so "no rationale" means "permanently refused") is BLOCKED:
 * only the system settings can change it.
 */
object PermissionStatus {
    fun of(granted: Boolean, canStillAsk: Boolean, askedBefore: Boolean = true): PermState = when {
        granted -> PermState.GRANTED
        canStillAsk || !askedBefore -> PermState.NOT_GRANTED
        else -> PermState.BLOCKED
    }

    /** Remember that Android has been asked for [perms] (a never-asked permission is not "Blocked"). */
    fun markAsked(context: Context, perms: Collection<String>) {
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().apply { perms.forEach { putBoolean(it, true) } }.apply()
    }

    /** [canStillAsk] from the Activity: the dialog is still possible when a rationale is due. */
    fun of(permission: String, context: Context, askedBefore: Boolean = true): PermState {
        val granted = context.checkSelfPermission(permission) == android.content.pm.PackageManager.PERMISSION_GRANTED
        val act = generateSequence(context) { (it as? ContextWrapper)?.baseContext }.filterIsInstance<Activity>().firstOrNull()
        return of(granted, act?.shouldShowRequestPermissionRationale(permission) == true, askedBefore)
    }
}

private class PermRow(val permission: String, val label: Int, val reason: Int)

/** Which permissions Android has been asked for (start-up intro, tabs, or this list): "never asked" must not read as Blocked. */
internal const val PREFS = "perm_dialog"

private fun rows(): List<PermRow> = buildList {
    add(PermRow(Manifest.permission.READ_CONTACTS, R.string.perm_contacts, R.string.perm_contacts_why))
    add(PermRow(Manifest.permission.READ_CALL_LOG, R.string.perm_calllog, R.string.perm_calllog_why))
    add(PermRow(Manifest.permission.CALL_PHONE, R.string.perm_call, R.string.perm_call_why))
    add(PermRow(Manifest.permission.READ_PHONE_STATE, R.string.perm_state, R.string.perm_state_why))
    add(PermRow(Manifest.permission.READ_PHONE_NUMBERS, R.string.perm_numbers, R.string.perm_numbers_why))
    add(PermRow(Manifest.permission.RECORD_AUDIO, R.string.perm_mic, R.string.perm_mic_why))
    add(PermRow(Manifest.permission.BLUETOOTH_CONNECT, R.string.perm_bt, R.string.perm_bt_why))
    if (Build.VERSION.SDK_INT >= 33) add(PermRow(Manifest.permission.POST_NOTIFICATIONS, R.string.perm_notif, R.string.perm_notif_why))
}

/** Lists every permission the app uses with why and its current state; refreshes when coming back from system settings. */
@Composable
fun PermissionsDialog(onDismiss: () -> Unit, onChanged: () -> Unit) {
    val ctx = LocalContext.current
    var tick by remember { mutableIntStateOf(0) }
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { tick++ ; onChanged() }
    val prefs = remember { ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE) }
    var lastAsked by remember { mutableStateOf<String?>(null) }
    val ask = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) {
        lastAsked?.let { p -> prefs.edit().putBoolean(p, true).apply() }
        tick++; onChanged()
    }
    val list = remember { rows() }
    AlertDialog(
        onDismissRequest = onDismiss,
        confirmButton = { TextButton(onDismiss) { Text(stringResource(R.string.perm_close)) } },
        dismissButton = {
            TextButton({ runCatching { ctx.startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", ctx.packageName, null)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) } }) {
                Text(stringResource(R.string.perm_open_settings))
            }
        },
        title = { Text(stringResource(R.string.perm_title)) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                list.forEach { r ->
                    val st = remember(tick) { PermissionStatus.of(r.permission, ctx, askedBefore = prefs.getBoolean(r.permission, false)) }
                    Column(Modifier.fillMaxWidth()) {
                        Text(stringResource(r.label), style = BrainType.label, color = BrainTheme.colors.t1)
                        Text(stringResource(r.reason), style = BrainType.meta, color = BrainTheme.colors.t3)
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                            Text(stringResource(when (st) {
                                PermState.GRANTED -> R.string.perm_granted
                                PermState.NOT_GRANTED -> R.string.perm_not_granted
                                PermState.BLOCKED -> R.string.perm_blocked
                            }), style = BrainType.label, color = BrainTheme.colors.t2)
                            if (st == PermState.NOT_GRANTED) TextButton({ lastAsked = r.permission; ask.launch(r.permission) }) { Text(stringResource(R.string.perm_grant)) }
                        }
                        if (st == PermState.BLOCKED) Text(stringResource(R.string.perm_blocked_hint), style = BrainType.meta, color = BrainTheme.colors.t3)
                    }
                }
                Spacer(Modifier.height(4.dp))
            }
        },
    )
}
