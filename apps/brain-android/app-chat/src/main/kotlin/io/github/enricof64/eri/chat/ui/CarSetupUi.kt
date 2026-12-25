// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.ui.theme.assistantLabel
import android.Manifest
import android.content.ActivityNotFoundException
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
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
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.core.content.ContextCompat
import androidx.lifecycle.compose.LifecycleResumeEffect
import io.github.enricof64.eri.assist.device.DeviceAccess
import io.github.enricof64.eri.assist.device.PlacesStore
import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.chat.car.CarInstallSource
import io.github.enricof64.eri.chat.car.ChatNotificationListener
import io.github.enricof64.eri.shared.assist.car.CarPhoneTools
import io.github.enricof64.eri.shared.device.DevicePermission
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

/**
 * SPEC §172 «Abilita ERI in auto»: everything the car call's phone tools need,
 * granted ONCE on the phone (at the wheel nothing can be granted), each with
 * its reason. Settings → «ERI in auto». The car works without any of them: a
 * tool that misses its permission makes ERI say what to enable here.
 */
object CarSetup {
    /** The car tools' permissions still missing (the microphone is asked by the car itself, §170). */
    fun missing(context: Context): List<DevicePermission> =
        CarPhoneTools.PERMISSIONS.filter { !DeviceAccess.granted(context, it) }

    fun micGranted(context: Context): Boolean =
        ContextCompat.checkSelfPermission(context, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

    /** The system page where ERI Chat's notification access is switched on. */
    fun openNotificationAccess(context: Context) {
        val detail = Intent(Settings.ACTION_NOTIFICATION_LISTENER_DETAIL_SETTINGS).putExtra(
            Settings.EXTRA_NOTIFICATION_LISTENER_COMPONENT_NAME,
            ComponentName(context, ChatNotificationListener::class.java).flattenToString(),
        )
        try {
            context.startActivity(detail)
        } catch (e: ActivityNotFoundException) {
            runCatching { context.startActivity(Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS)) }
        }
    }
}

@Composable
fun CarSetupSection(modifier: Modifier = Modifier) {
    val context = LocalContext.current
    var refresh by remember { mutableIntStateOf(0) }
    LifecycleResumeEffect(Unit) { refresh++; onPauseOrDispose { } }
    val missing = remember(refresh) { CarSetup.missing(context) }
    val mic = remember(refresh) { CarSetup.micGranted(context) }
    val ask = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { refresh++ }

    fun request(perms: List<DevicePermission>, withMic: Boolean) {
        val runtime = perms.flatMap { DeviceAccess.runtime(it).toList() } + if (withMic) listOf(Manifest.permission.RECORD_AUDIO) else emptyList()
        if (runtime.isNotEmpty()) ask.launch(runtime.toTypedArray())
        else if (DevicePermission.NOTIFICATIONS in perms) CarSetup.openNotificationAccess(context)
    }

    Column(modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(Space.md)) {
        Text(stringResource(R.string.car_setup_intro, assistantLabel()), style = MaterialTheme.typography.bodyMedium, color = BrainTheme.colors.t2)
        // SPEC §183: will Android Auto list the app (installed by Google Play?)
        CarInstallCard()
        val allOk = missing.isEmpty() && mic
        if (!allOk) {
            Button(onClick = {
                // the dialogs first; the notification access (a settings page) has its own row
                val runtime = missing.filter { it != DevicePermission.NOTIFICATIONS }
                if (runtime.isNotEmpty() || !mic) request(runtime, withMic = !mic) else request(missing, withMic = false)
            }) { Text(stringResource(Res.string.car_setup_enable_all)) }
        } else {
            Text(stringResource(Res.string.car_setup_all_ok), style = MaterialTheme.typography.titleSmall, color = BrainTheme.colors.t1)
        }
        CarPermissionRow(stringResource(Res.string.car_setup_mic), stringResource(Res.string.car_setup_mic_why, assistantLabel()), mic) {
            ask.launch(arrayOf(Manifest.permission.RECORD_AUDIO))
        }
        CarPhoneTools.PERMISSIONS.forEach { p ->
            val (title, why) = texts(p)
            CarPermissionRow(stringResource(title), stringResource(why, assistantLabel()), p !in missing) {
                if (p == DevicePermission.NOTIFICATIONS) CarSetup.openNotificationAccess(context) else request(listOf(p), withMic = false)
            }
        }
        CarPlacesCard()
        Text(stringResource(Res.string.car_setup_limits, assistantLabel()), style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t2)
    }
}

private fun texts(p: DevicePermission): Pair<Int, Int> = when (p) {
    DevicePermission.PHONE -> R.string.car_setup_phone to R.string.car_setup_phone_why
    DevicePermission.SMS -> R.string.car_setup_sms to R.string.car_setup_sms_why
    DevicePermission.CONTACTS -> R.string.car_setup_contacts to R.string.car_setup_contacts_why
    DevicePermission.NOTIFICATIONS -> R.string.car_setup_notifications to R.string.car_setup_notifications_why
    DevicePermission.CALENDAR -> R.string.car_setup_calendar to R.string.car_setup_calendar_why
    else -> R.string.car_setup_title to R.string.car_setup_intro
}

@Composable
private fun CarPermissionRow(title: String, why: String, granted: Boolean, onEnable: () -> Unit) {
    Surface(shape = MaterialTheme.shapes.large, color = BrainTheme.colors.s2, modifier = Modifier.fillMaxWidth()) {
        Row(Modifier.padding(Space.md), verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(title, style = MaterialTheme.typography.titleSmall)
                Text(why, style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t2)
            }
            if (granted) {
                Text(stringResource(Res.string.car_setup_on), style = MaterialTheme.typography.labelLarge, color = BrainTheme.colors.t2)
            } else {
                TextButton(onClick = onEnable) { Text(stringResource(Res.string.car_setup_enable)) }
            }
        }
    }
}

/**
 * SPEC §183: Android Auto lists Car App Library apps only when Google Play
 * started the install ([CarInstallSource]); if not, how to reinstall.
 */
@Composable
private fun CarInstallCard() {
    val context = LocalContext.current
    val info = remember { CarInstallSource.read(context) }
    Surface(shape = MaterialTheme.shapes.large, color = BrainTheme.colors.s2, modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(Space.md)) {
            Text(stringResource(Res.string.car_install_title), style = MaterialTheme.typography.titleSmall)
            val text = if (info.status == CarInstallSource.Status.PLAY) {
                stringResource(Res.string.car_install_play, assistantLabel())
            } else {
                stringResource(Res.string.car_install_not_play, info.origin ?: stringResource(Res.string.car_install_unknown))
            }
            Text(text, style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t2)
        }
    }
}

/** «Portami a casa»: the addresses of «casa» and «lavoro», kept on this phone only. */
@Composable
private fun CarPlacesCard() {
    val context = LocalContext.current
    val store = remember { PlacesStore(context) }
    val saved = remember { store.all() }
    var home by remember { mutableStateOf(saved["casa"].orEmpty()) }
    var work by remember { mutableStateOf(saved["lavoro"].orEmpty()) }
    var done by remember { mutableStateOf(false) }
    Surface(shape = MaterialTheme.shapes.large, color = BrainTheme.colors.s2, modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(Space.md)) {
            Text(stringResource(Res.string.car_setup_places), style = MaterialTheme.typography.titleSmall)
            Text(stringResource(Res.string.car_setup_places_why), style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t2)
            Spacer(Modifier.height(Space.sm))
            OutlinedTextField(home, { home = it; done = false }, label = { Text(stringResource(Res.string.car_setup_home)) }, singleLine = true, modifier = Modifier.fillMaxWidth())
            OutlinedTextField(work, { work = it; done = false }, label = { Text(stringResource(Res.string.car_setup_work)) }, singleLine = true, modifier = Modifier.fillMaxWidth())
            Row(verticalAlignment = Alignment.CenterVertically) {
                TextButton(onClick = {
                    store.save(store.all() + mapOf("casa" to home, "lavoro" to work))
                    done = true
                }) { Text(stringResource(Res.string.car_setup_save)) }
                if (done) Text(stringResource(Res.string.car_setup_saved), style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t2)
            }
        }
    }
}
