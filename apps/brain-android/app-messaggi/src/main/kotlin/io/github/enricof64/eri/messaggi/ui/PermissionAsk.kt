// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi.ui

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import io.github.enricof64.eri.messaggi.R

/**
 * A permission asked where the feature that needs it is first used, with one line that says why, never in a row at first launch.
 * Each permission is explained at most once: after "Not now" or an answer the app does not ask again (Settings stays the way back).
 */
internal object PermissionPolicy {
    /** [Manifest.permission.POST_NOTIFICATIONS] only exists as a runtime permission from Android 13. */
    fun applies(permission: String, sdk: Int): Boolean = permission != Manifest.permission.POST_NOTIFICATIONS || sdk >= Build.VERSION_CODES.TIRAMISU

    /** The first of [wanted] still worth explaining: it applies, is not granted yet, and was never asked before. Null = nothing to ask. */
    fun nextToAsk(wanted: List<String>, sdk: Int, granted: (String) -> Boolean, askedBefore: (String) -> Boolean): String? =
        wanted.firstOrNull { applies(it, sdk) && !granted(it) && !askedBefore(it) }
}

/** What the person was already asked, so that a refusal is respected. */
internal class AskedPermissions(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("permissions_asked", Context.MODE_PRIVATE)
    fun asked(permission: String): Boolean = prefs.getBoolean(permission, false)
    fun markAsked(permission: String) { prefs.edit().putBoolean(permission, true).apply() }
}

private fun why(permission: String): Int = when (permission) {
    Manifest.permission.READ_CONTACTS -> R.string.perm_why_contacts
    Manifest.permission.READ_PHONE_STATE -> R.string.perm_why_sim
    else -> R.string.perm_why_notifications
}

/**
 * Asks [wanted] one at a time, each behind a dialog with its one-line reason, then calls [onDone] (also when everything was granted, refused
 * or asked before). Draws only the dialog, so a screen can hold its content back until [onDone] when it needs the answer first.
 */
@Composable
internal fun AskPermissionsInContext(wanted: List<String>, onDone: (grantedAll: Boolean) -> Unit) {
    val context = LocalContext.current
    val store = remember { AskedPermissions(context) }
    // bumped after every answer so that the next permission is looked at again
    var round by rememberSaveable { mutableIntStateOf(0) }
    val isGranted = { p: String -> context.checkSelfPermission(p) == PackageManager.PERMISSION_GRANTED }
    val next = remember(round) { PermissionPolicy.nextToAsk(wanted, Build.VERSION.SDK_INT, isGranted, store::asked) }
    val launcher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { round++ }
    if (next == null) {
        LaunchedEffect(Unit) { onDone(wanted.all { !PermissionPolicy.applies(it, Build.VERSION.SDK_INT) || isGranted(it) }) }
        return
    }
    AlertDialog(
        onDismissRequest = { store.markAsked(next); round++ },
        text = { Text(stringResource(why(next))) },
        confirmButton = { TextButton({ store.markAsked(next); launcher.launch(next) }) { Text(stringResource(R.string.perm_allow)) } },
        dismissButton = { TextButton({ store.markAsked(next); round++ }) { Text(stringResource(R.string.perm_not_now)) } },
    )
}
