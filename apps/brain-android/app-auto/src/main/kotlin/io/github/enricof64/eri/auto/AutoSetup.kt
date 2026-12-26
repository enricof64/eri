// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.auto

import io.github.enricof64.eri.shared.profile.assistantSentenceName
import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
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
import androidx.compose.material3.OutlinedButton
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
import io.github.enricof64.eri.auto.car.CarInstallSource
import io.github.enricof64.eri.shared.device.DevicePermission
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space

/**
 * What the car call needs, granted ONCE on the phone (at the wheel nothing can be granted), each
 * with its reason. The microphone is asked by the car itself too, but doing it here is calmer.
 * ERI Auto asks for nothing else: the page says so.
 */
object AutoSetup {
    /** The phone permissions of the car tools, in the order the page lists them (besides the microphone). */
    val PERMISSIONS: List<DevicePermission> = listOf(DevicePermission.PHONE, DevicePermission.CONTACTS)

    /** The page of the app named in the messages ERI says, and in the toast at the start of a call. */
    const val SETUP_PAGE = "ERI Auto"

    fun missing(context: Context): List<DevicePermission> = PERMISSIONS.filter { !DeviceAccess.granted(context, it) }

    fun micGranted(context: Context): Boolean =
        ContextCompat.checkSelfPermission(context, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
}

@Composable
fun AutoSetupSection(serverUrl: String, onSignOut: () -> Unit, modifier: Modifier = Modifier) {
    val context = LocalContext.current
    var refresh by remember { mutableIntStateOf(0) }
    LifecycleResumeEffect(Unit) { refresh++; onPauseOrDispose { } }
    val missing = remember(refresh) { AutoSetup.missing(context) }
    val mic = remember(refresh) { AutoSetup.micGranted(context) }
    val ask = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { refresh++ }

    fun request(perms: List<DevicePermission>, withMic: Boolean) {
        val runtime = perms.flatMap { DeviceAccess.runtime(it).toList() } + if (withMic) listOf(Manifest.permission.RECORD_AUDIO) else emptyList()
        if (runtime.isNotEmpty()) ask.launch(runtime.toTypedArray())
    }

    Column(modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(Space.md)) {
        Text(stringResource(R.string.setup_intro, context.autoContainer.profiles.assistantSentenceName()), style = MaterialTheme.typography.bodyMedium, color = BrainTheme.colors.t2)
        Text(stringResource(R.string.setup_signed_in, serverUrl), style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t2)
        // will Android Auto list the app? (installed by Google Play?)
        AutoInstallCard()
        val allOk = missing.isEmpty() && mic
        if (!allOk) {
            Button(onClick = { request(missing, withMic = !mic) }) { Text(stringResource(R.string.setup_enable_all)) }
        } else {
            Text(stringResource(R.string.setup_all_ok), style = MaterialTheme.typography.titleSmall, color = BrainTheme.colors.t1)
        }
        PermissionRow(stringResource(R.string.perm_mic), stringResource(R.string.perm_mic_why, context.autoContainer.profiles.assistantSentenceName()), mic) {
            ask.launch(arrayOf(Manifest.permission.RECORD_AUDIO))
        }
        AutoSetup.PERMISSIONS.forEach { p ->
            val (title, why) = when (p) {
                DevicePermission.PHONE -> R.string.perm_phone to R.string.perm_phone_why
                else -> R.string.perm_contacts to R.string.perm_contacts_why
            }
            PermissionRow(stringResource(title), stringResource(why), p !in missing) { request(listOf(p), withMic = false) }
        }
        PlacesCard()
        Text(stringResource(R.string.setup_limits), style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t2)
        TextButton(onClick = onSignOut) { Text(stringResource(R.string.setup_sign_out)) }
    }
}

@Composable
private fun PermissionRow(title: String, why: String, granted: Boolean, onEnable: () -> Unit) {
    Surface(shape = MaterialTheme.shapes.large, color = BrainTheme.colors.s2, modifier = Modifier.fillMaxWidth()) {
        Row(Modifier.padding(Space.md), verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(title, style = MaterialTheme.typography.titleSmall)
                Text(why, style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t2)
            }
            if (granted) {
                Text(stringResource(R.string.perm_on), style = MaterialTheme.typography.labelLarge, color = BrainTheme.colors.t2)
            } else {
                OutlinedButton(onClick = onEnable) { Text(stringResource(R.string.perm_enable)) }
            }
        }
    }
}

/** Will Android Auto list the app? It does only when Google Play installed it. */
@Composable
private fun AutoInstallCard() {
    val context = LocalContext.current
    val info = remember { CarInstallSource.read(context) }
    Surface(shape = MaterialTheme.shapes.large, color = BrainTheme.colors.s2, modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(Space.md)) {
            Text(stringResource(R.string.install_title), style = MaterialTheme.typography.titleSmall)
            val text = if (info.status == CarInstallSource.Status.PLAY) {
                stringResource(R.string.install_play)
            } else {
                stringResource(R.string.install_not_play, info.origin ?: stringResource(R.string.install_unknown))
            }
            Text(text, style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t2)
        }
    }
}

/** «Portami a casa»: the addresses of «casa» and «lavoro», kept on this phone only. */
@Composable
private fun PlacesCard() {
    val context = LocalContext.current
    val store = remember { PlacesStore(context) }
    val saved = remember { store.all() }
    var home by remember { mutableStateOf(saved["casa"].orEmpty()) }
    var work by remember { mutableStateOf(saved["lavoro"].orEmpty()) }
    var done by remember { mutableStateOf(false) }
    Surface(shape = MaterialTheme.shapes.large, color = BrainTheme.colors.s2, modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(Space.md)) {
            Text(stringResource(R.string.places_title), style = MaterialTheme.typography.titleSmall)
            Text(stringResource(R.string.places_why), style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t2)
            Spacer(Modifier.height(Space.sm))
            OutlinedTextField(home, { home = it; done = false }, label = { Text(stringResource(R.string.places_home)) }, singleLine = true, modifier = Modifier.fillMaxWidth())
            OutlinedTextField(work, { work = it; done = false }, label = { Text(stringResource(R.string.places_work)) }, singleLine = true, modifier = Modifier.fillMaxWidth())
            Row(verticalAlignment = Alignment.CenterVertically) {
                TextButton(onClick = {
                    store.save(store.all() + mapOf("casa" to home, "lavoro" to work))
                    done = true
                }) { Text(stringResource(R.string.places_save)) }
                if (done) Text(stringResource(R.string.places_saved), style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t2)
            }
        }
    }
}
