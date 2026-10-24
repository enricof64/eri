package io.github.enricof64.eri.ui.profile

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.DirectionsCar
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.car.CarChat
import io.github.enricof64.eri.car.CarInstallSource
import io.github.enricof64.eri.car.CarInstallSource.Status
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space

/**
 * P6 «ERI in auto»: dice se Android Auto mostrerà ERI nel suo launcher e,
 * se no, come reinstallarla. Il tasto voce del volante resta comunque a
 * Gemini/Assistente Google: Android Auto non lo cede ad app di terze parti.
 * L'escamotage per non passare dal launcher è la chat nelle notifiche
 * ([CarChat]): qui la si accende/spegne e la si prova sul telefono.
 */
@Composable
fun AndroidAutoCard(modifier: Modifier = Modifier) {
    val ctx = LocalContext.current
    val info = remember { CarInstallSource.read(ctx) }
    val ok = info.status == Status.PLAY
    Surface(
        color = MaterialTheme.colorScheme.surfaceContainer, shape = MaterialTheme.shapes.large,
        modifier = modifier.fillMaxWidth().padding(horizontal = Space.lg),
    ) {
        Row(Modifier.padding(Space.lg), verticalAlignment = Alignment.CenterVertically) {
            Icon(Icons.Rounded.DirectionsCar, null, tint = if (ok) BrainTheme.colors.aqua else BrainTheme.colors.amber, modifier = Modifier.size(28.dp))
            Spacer(Modifier.width(Space.lg))
            Column(Modifier.weight(1f)) {
                Text("Android Auto", style = MaterialTheme.typography.titleSmall)
                val origin = info.initiating ?: info.installing ?: "sconosciuta"
                Text(
                    when (info.status) {
                        Status.PLAY ->
                            "ERI compare nel launcher dell'auto: aprila da lì e tocca «Parla con ERI». " +
                                "Il tasto voce del volante resta a Gemini."
                        Status.NOT_PLAY, Status.UNKNOWN ->
                            "Android Auto nasconde ERI: è installata da «$origin», non da Google Play, e " +
                                "«Origini sconosciute» non vale per le app dell'auto a template. Reinstallala con " +
                                "Obtainium usando Shizuku e «Impostare Google Play come fonte di installazione»."
                    },
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                var greet by remember { mutableStateOf(CarChat.autoGreet(ctx)) }
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        "Chat di ERI nelle notifiche dell'auto: quando Android Auto si collega, ERI ti scrive; " +
                            "rispondi a voce (tocca il messaggio o «Hey Google, rispondi») e ti risponde lei.",
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                        modifier = Modifier.weight(1f),
                    )
                    Switch(checked = greet, onCheckedChange = { greet = it; CarChat.setAutoGreet(ctx, it) })
                }
                TextButton(onClick = { CarChat.greet(ctx) }) { Text("Apri la chat ora") }
            }
        }
    }
}
