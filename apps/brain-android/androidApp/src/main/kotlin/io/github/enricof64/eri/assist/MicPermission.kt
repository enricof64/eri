// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist

import android.Manifest
import android.content.Intent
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
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.assist.voice.hasMicPermission
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space

/** Il testo che spiega PERCHÉ il microfono, uguale nell'Assist e nella chat. */
const val MIC_RATIONALE =
    "ERI ascolta solo mentre l'Assist o la chat vocale sono aperti. Il telefono capisce da solo quando hai finito di " +
        "parlare e manda l'audio della domanda al TUO server ERI Brain, per la trascrizione: niente registrazioni " +
        "in background, niente servizi di terzi. Puoi togliere il permesso quando vuoi dalle impostazioni."

/** Scheda di spiegazione del permesso del microfono, riusata da overlay, chat e attività. */
@Composable
fun MicRationaleCard(
    permanentlyDenied: Boolean,
    onAllow: () -> Unit,
    onOpenSettings: () -> Unit,
    onLater: () -> Unit,
    modifier: Modifier = Modifier,
) {
    Column(modifier) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Box(
                Modifier.size(40.dp).background(BrainTheme.colors.s2, MaterialTheme.shapes.small),
                contentAlignment = Alignment.Center,
            ) { Icon(Icons.Rounded.Mic, null, tint = BrainTheme.colors.t1) }
            Spacer(Modifier.size(Space.md))
            Text("Per parlare con ERI serve il microfono", style = MaterialTheme.typography.titleMedium)
        }
        Spacer(Modifier.height(Space.md))
        Text(MIC_RATIONALE, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
        if (permanentlyDenied) {
            Spacer(Modifier.height(Space.sm))
            Text(
                "Android non mostra più la richiesta: il permesso va attivato a mano in Impostazioni → Permessi → Microfono.",
                style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t2,
            )
        }
        Spacer(Modifier.height(Space.lg))
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End, verticalAlignment = Alignment.CenterVertically) {
            TextButton(onClick = onLater) { Text("Non ora · scrivo") }
            Spacer(Modifier.size(Space.sm))
            if (permanentlyDenied) Button(onClick = onOpenSettings) { Text("Apri impostazioni") }
            else Button(onClick = onAllow) { Text("Consenti microfono") }
        }
    }
}

/**
 * Attività trasparente che chiede il permesso del microfono. Serve all'Assist:
 * una VoiceInteractionSession non è un'Activity e non può chiedere permessi da
 * sola. Al ritorno riapre l'Assist, che ricomincia ad ascoltare.
 */
class MicPermissionActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (hasMicPermission()) { done(true); return }
        setContent {
            io.github.enricof64.eri.ui.theme.BrainAppTheme(systemBars = false) {
                var denied by remember { mutableStateOf(false) }
                val launcher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
                    if (ok) done(true)
                    // rifiutato e Android non lo richiederà più: si offre la via delle impostazioni
                    else denied = !shouldShowRequestPermissionRationale(Manifest.permission.RECORD_AUDIO)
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
                        MicRationaleCard(
                            permanentlyDenied = denied,
                            onAllow = { launcher.launch(Manifest.permission.RECORD_AUDIO) },
                            onOpenSettings = {
                                startActivity(
                                    Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", packageName, null))
                                        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
                                )
                                finish()
                            },
                            onLater = { done(false) },
                            modifier = Modifier.padding(Space.xl),
                        )
                    }
                }
            }
        }
    }

    private fun done(granted: Boolean) {
        if (granted && intent.getBooleanExtra(EXTRA_REOPEN_ASSIST, false)) {
            BrainVoiceInteractionService.reopen()
        }
        finish()
    }

    companion object {
        const val EXTRA_REOPEN_ASSIST = "reopen_assist"
    }
}
