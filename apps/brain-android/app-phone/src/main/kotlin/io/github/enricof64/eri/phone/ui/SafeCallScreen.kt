// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.ui

import android.telecom.TelecomManager
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.phone.R
import io.github.enricof64.eri.phone.data.RoleGate
import io.github.enricof64.eri.phone.domain.AudioRoute
import io.github.enricof64.eri.phone.domain.AudioUi
import io.github.enricof64.eri.phone.domain.CallModel
import io.github.enricof64.eri.phone.domain.CallState
import io.github.enricof64.eri.phone.domain.CallUi
import io.github.enricof64.eri.phone.incall.CallsRegistry
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.phone.resources.*

/**
 * G1: the plain in-call screen of safe mode — after a crash loop during calls, or when the
 * app's container could not be built. Only Telecom's controls (answer, decline, SIM, mute,
 * speaker, end), no orb, no Brain, no recorder: nothing that can crash again. A link goes
 * to the system's default-apps page to give the phone back to Samsung.
 */
@Composable
fun SafeCallScreen(calls: List<CallUi>, audio: AudioUi) {
    val c = BrainTheme.colors
    val ctx = LocalContext.current
    val p = CallModel.primary(calls) ?: return
    Column(Modifier.fillMaxSize().background(c.bg).statusBarsPadding().navigationBarsPadding().padding(24.dp),
        horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text(stringResource(R.string.safe_title), style = BrainType.label, color = c.amber, textAlign = TextAlign.Center)
        Spacer(Modifier.height(24.dp))
        Text(p.title, style = BrainType.display, color = c.t1)
        Text(p.state.name.lowercase(), style = BrainType.mono, color = c.t3)
        Spacer(Modifier.weight(1f))
        when {
            p.state == CallState.RINGING && p.incoming -> Row(horizontalArrangement = Arrangement.spacedBy(16.dp)) {
                Big(stringResource(Res.string.decline), c.rose) { CallsRegistry.reject(p.id) }
                Big(stringResource(Res.string.answer), c.aqua) { CallsRegistry.answer(p.id) }
            }
            p.state == CallState.SELECT_ACCOUNT -> {
                val tm = ctx.getSystemService(TelecomManager::class.java)
                CallsRegistry.accountsFor(p.id).forEach { h ->
                    val label = runCatching { tm?.getPhoneAccount(h)?.label?.toString() }.getOrNull() ?: h.id
                    Big(label, c.s2, textColor = c.t1) { CallsRegistry.selectAccount(p.id, h) }
                }
                Big(stringResource(Res.string.ctl_end), c.rose) { CallsRegistry.end(p.id) }
            }
            else -> {
                Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    Big(stringResource(Res.string.ctl_mute) + if (audio.muted) " ✓" else "", c.s2, textColor = c.t1) { CallsRegistry.mute(!audio.muted) }
                    Big(stringResource(Res.string.ctl_speaker) + if (audio.route == AudioRoute.SPEAKER) " ✓" else "", c.s2, textColor = c.t1) {
                        CallsRegistry.route(if (audio.route == AudioRoute.SPEAKER) AudioRoute.EARPIECE else AudioRoute.SPEAKER)
                    }
                }
                Big(stringResource(Res.string.ctl_end), c.rose) { CallsRegistry.end(p.id) }
            }
        }
        Spacer(Modifier.height(16.dp))
        Text(stringResource(R.string.role_back), style = BrainType.label, color = c.t2,
            modifier = Modifier.clip(CircleShape).clickable { runCatching { ctx.startActivity(RoleGate.manageDefaultsIntent()) } }.padding(12.dp))
    }
}

@Composable
private fun Big(label: String, bg: Color, textColor: Color = BrainTheme.colors.bg, onClick: () -> Unit) {
    Text(label, style = BrainType.cardTitle, color = textColor, textAlign = TextAlign.Center,
        modifier = Modifier.clip(CircleShape).background(bg).clickable(onClick = onClick).padding(horizontal = 28.dp, vertical = 18.dp))
}
