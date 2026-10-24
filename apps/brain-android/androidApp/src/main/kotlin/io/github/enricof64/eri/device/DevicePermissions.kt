package io.github.enricof64.eri.device

import android.Manifest
import android.app.NotificationManager
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Bundle
import android.provider.Settings
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import io.github.enricof64.eri.assist.BrainVoiceInteractionService
import io.github.enricof64.eri.shared.device.DevicePermission
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.BrainAppTheme
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space

/**
 * Permessi degli strumenti del telefono (P2). Regola del progetto: si chiedono
 * al PRIMO USO, con una riga di spiegazione, mai all'avvio dell'app. Durante
 * un turno vocale lo strumento non apre nulla: risponde `permission_required`
 * e l'Assist mostra il chip «Consenti …» (vedi DeviceUi.kt).
 */
object DevicePermissions {
    /** Permessi runtime (dialog di sistema). Vuoto = si concede dalle impostazioni. */
    fun runtime(p: DevicePermission): Array<String> = when (p) {
        DevicePermission.CONTACTS -> arrayOf(Manifest.permission.READ_CONTACTS)
        DevicePermission.SMS -> arrayOf(Manifest.permission.SEND_SMS)
        DevicePermission.PHONE -> arrayOf(Manifest.permission.CALL_PHONE)
        DevicePermission.CALENDAR -> arrayOf(Manifest.permission.READ_CALENDAR, Manifest.permission.WRITE_CALENDAR)
        // both: Android 12+ lets the person pick «approssimativa» in the same dialog
        DevicePermission.LOCATION -> arrayOf(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION)
        DevicePermission.NOTIFICATIONS, DevicePermission.DND -> emptyArray()
    }

    fun granted(context: Context, p: DevicePermission): Boolean = when (p) {
        DevicePermission.NOTIFICATIONS ->
            NotificationManagerCompat.getEnabledListenerPackages(context).contains(context.packageName)
        DevicePermission.DND ->
            context.getSystemService(NotificationManager::class.java)?.isNotificationPolicyAccessGranted == true
        // precise OR approximate is enough (approximate = ~1 km answers)
        DevicePermission.LOCATION -> runtime(p).any { ContextCompat.checkSelfPermission(context, it) == PackageManager.PERMISSION_GRANTED }
        else -> runtime(p).all { ContextCompat.checkSelfPermission(context, it) == PackageManager.PERMISSION_GRANTED }
    }

    /** La pagina delle impostazioni per i permessi «speciali». */
    fun settingsIntent(context: Context, p: DevicePermission): Intent = when (p) {
        DevicePermission.NOTIFICATIONS ->
            Intent(Settings.ACTION_NOTIFICATION_LISTENER_DETAIL_SETTINGS).putExtra(
                Settings.EXTRA_NOTIFICATION_LISTENER_COMPONENT_NAME,
                ComponentName(context, BrainNotificationListener::class.java).flattenToString(),
            )
        DevicePermission.DND -> Intent(Settings.ACTION_NOTIFICATION_POLICY_ACCESS_SETTINGS)
        else -> Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", context.packageName, null))
    }

    /** Ripiego se la pagina di dettaglio non esiste (alcune ROM). */
    fun fallbackSettingsIntent(p: DevicePermission): Intent? = when (p) {
        DevicePermission.NOTIFICATIONS -> Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS)
        else -> null
    }

    /** Una riga: perché ERI ne ha bisogno. */
    fun rationale(p: DevicePermission): String = when (p) {
        DevicePermission.CONTACTS -> "Per trovare il numero di chi nomini («scrivi ad Anna»). La rubrica resta sul telefono: al server va solo il contatto che serve."
        DevicePermission.SMS -> "Per mandare gli SMS che detti. Ogni messaggio ti viene mostrato prima, e parte solo se tocchi «Esegui»."
        DevicePermission.PHONE -> "Per far partire le chiamate che chiedi. Ogni chiamata la confermi tu prima."
        DevicePermission.CALENDAR -> "Per leggere i tuoi impegni e aggiungere quelli che detti (con conferma)."
        DevicePermission.LOCATION -> "Per rispondere a «che tempo fa?», «dove sono?» e «una farmacia qui vicino» con la posizione di adesso. Solo mentre usi l'app e solo quando chiedi; il server la usa per quella risposta e non la conserva."
        DevicePermission.NOTIFICATIONS -> "Per leggerti le notifiche quando lo chiedi. App di banche e password escluse, codici numerici mascherati. Si attiva dalle impostazioni."
        DevicePermission.DND -> "Per accendere e spegnere «Non disturbare» quando lo chiedi. Si attiva dalle impostazioni."
    }

    fun requestIntent(context: Context, p: DevicePermission, reopenAssist: Boolean): Intent =
        Intent(context, DevicePermissionActivity::class.java)
            .putExtra(DevicePermissionActivity.EXTRA_PERMISSION, p.key)
            .putExtra(DevicePermissionActivity.EXTRA_REOPEN_ASSIST, reopenAssist)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
}

/**
 * Attività trasparente con la spiegazione e la richiesta di UN permesso degli
 * strumenti (stesso schema di MicPermissionActivity). Per i permessi speciali
 * apre la pagina giusta delle impostazioni.
 */
class DevicePermissionActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val p = intent.getStringExtra(EXTRA_PERMISSION)?.let { DevicePermission.fromKey(it) }
        if (p == null || DevicePermissions.granted(this, p)) { done(p != null); return }
        setContent {
            BrainAppTheme(systemBars = false) {
                var denied by remember { mutableStateOf(false) }
                val launcher = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { res ->
                    // granted() and not «all»: «approssimativa» is a valid answer for the location
                    if (res.values.all { it } || DevicePermissions.granted(this, p)) done(true)
                    else denied = DevicePermissions.runtime(p).none { shouldShowRequestPermissionRationale(it) }
                }
                Box(
                    Modifier.fillMaxSize().background(Color.Black.copy(alpha = 0.45f))
                        .clickable(remember { MutableInteractionSource() }, null) { done(false) },
                    contentAlignment = Alignment.BottomCenter,
                ) {
                    Surface(
                        color = MaterialTheme.colorScheme.surfaceContainerLow,
                        shape = MaterialTheme.shapes.extraLarge,
                        modifier = Modifier.navigationBarsPadding().padding(Space.lg).widthIn(max = 560.dp)
                            .clickable(remember { MutableInteractionSource() }, null) {},
                    ) {
                        Column(Modifier.padding(Space.xl)) {
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Box(
                                    Modifier.size(40.dp).background(BrainTheme.colors.amberContainer, MaterialTheme.shapes.medium),
                                    contentAlignment = Alignment.Center,
                                ) { Icon(Icons.Rounded.Lock, null, tint = BrainTheme.colors.t2) }
                                Spacer(Modifier.size(Space.md))
                                Text("ERI chiede: ${p.label}", style = MaterialTheme.typography.titleMedium)
                            }
                            Spacer(Modifier.height(Space.md))
                            Text(
                                DevicePermissions.rationale(p),
                                style = MaterialTheme.typography.bodyMedium,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                            if (denied) {
                                Spacer(Modifier.height(Space.sm))
                                Text(
                                    "Android non mostra più la richiesta: va attivato a mano in Impostazioni → Permessi.",
                                    style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t2,
                                )
                            }
                            Spacer(Modifier.height(Space.lg))
                            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End, verticalAlignment = Alignment.CenterVertically) {
                                TextButton(onClick = { done(false) }) { Text("Non ora") }
                                Spacer(Modifier.size(Space.sm))
                                val special = DevicePermissions.runtime(p).isEmpty()
                                Button(onClick = {
                                    if (special || denied) openSettings(p) else launcher.launch(DevicePermissions.runtime(p))
                                }) { Text(if (special || denied) "Apri impostazioni" else "Consenti") }
                            }
                        }
                    }
                }
            }
        }
    }

    private fun openSettings(p: DevicePermission) {
        val ok = runCatching { startActivity(DevicePermissions.settingsIntent(this, p).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }.isSuccess
        if (!ok) DevicePermissions.fallbackSettingsIntent(p)?.let { runCatching { startActivity(it.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) } }
        finish()
    }

    private fun done(granted: Boolean) {
        if (granted && intent.getBooleanExtra(EXTRA_REOPEN_ASSIST, false)) BrainVoiceInteractionService.reopen()
        finish()
    }

    companion object {
        const val EXTRA_PERMISSION = "permission"
        const val EXTRA_REOPEN_ASSIST = "reopen_assist"
    }
}
