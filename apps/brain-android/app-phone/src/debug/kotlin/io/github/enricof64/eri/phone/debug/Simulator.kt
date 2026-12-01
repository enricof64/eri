// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.debug

import android.annotation.SuppressLint
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.telecom.Conference
import android.telecom.Connection
import android.telecom.ConnectionRequest
import android.telecom.ConnectionService
import android.telecom.DisconnectCause
import android.telecom.PhoneAccount
import android.telecom.PhoneAccountHandle
import android.telecom.TelecomManager
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.phone.data.RoleGate
import io.github.enricof64.eri.phone.domain.SimulatorGate
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.BrainCardHeader
import io.github.enricof64.eri.ui.theme.BrainAppTheme
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType

/**
 * G25 (SPEC §189.23): a DEBUG-ONLY call simulator, the idea of AOSP/GrapheneOS Dialer's
 * simulator (Apache-2.0; nothing copied): a fake call provider whose calls go through
 * Telecom to ERI's InCallService exactly like carrier calls — ringing, call waiting,
 * outgoing with post-dial tones, hold, conference, remote hang-up, «which SIM?» — so the
 * in-call screen can be exercised without a SIM, a second phone or real calls. Release
 * builds do not contain it. Android asks to enable the account once (Settings → Calling
 * accounts); the page opens that setting.
 */
object Sim {
    private val handler = Handler(Looper.getMainLooper())
    internal val live = mutableListOf<SimConnection>()

    fun handle(ctx: Context) = PhoneAccountHandle(ComponentName(ctx, SimConnectionService::class.java), "eri-simulator")

    fun register(ctx: Context) {
        val tm = ctx.getSystemService(TelecomManager::class.java)
        tm.registerPhoneAccount(PhoneAccount.builder(handle(ctx), "ERI simulatore")
            .setCapabilities(PhoneAccount.CAPABILITY_CALL_PROVIDER)
            .setSupportedUriSchemes(listOf(PhoneAccount.SCHEME_TEL)).build())
    }

    /**
     * true/false when Android tells; null when it refuses to (reading an account can need
     * READ_PHONE_NUMBERS on some builds). Second source: enabled accounts are call-capable.
     */
    @SuppressLint("MissingPermission")
    fun enabledOrNull(ctx: Context): Boolean? {
        val tm = ctx.getSystemService(TelecomManager::class.java) ?: return null
        runCatching { tm.getPhoneAccount(handle(ctx)) }.getOrNull()?.let { return it.isEnabled }
        return runCatching { tm.callCapablePhoneAccounts.contains(handle(ctx)) }.getOrNull()?.takeIf { it }
    }

    fun incoming(ctx: Context, number: String) {
        ctx.getSystemService(TelecomManager::class.java).addNewIncomingCall(handle(ctx),
            Bundle().apply { putParcelable(TelecomManager.EXTRA_INCOMING_CALL_ADDRESS, Uri.fromParts("tel", number, null)) })
    }

    @SuppressLint("MissingPermission")
    fun outgoing(ctx: Context, number: String, viaSimulator: Boolean) {
        ctx.getSystemService(TelecomManager::class.java).placeCall(Uri.fromParts("tel", number, null),
            Bundle().apply { if (viaSimulator) putParcelable(TelecomManager.EXTRA_PHONE_ACCOUNT_HANDLE, handle(ctx)) })
    }

    fun remoteHangUp() { live.toList().forEach { it.end(DisconnectCause.REMOTE) } }

    internal fun later(ms: Long, f: () -> Unit) { handler.postDelayed(f, ms) }
}

class SimConnection(private val number: String, incoming: Boolean) : Connection() {
    init {
        setAddress(Uri.fromParts("tel", number, null), TelecomManager.PRESENTATION_ALLOWED)
        connectionCapabilities = CAPABILITY_HOLD or CAPABILITY_SUPPORT_HOLD or CAPABILITY_MUTE or CAPABILITY_MERGE_CONFERENCE
        audioModeIsVoip = false
        if (incoming) setRinging() else {
            setDialing()
            Sim.later(2_500) {
                if (state == STATE_DIALING) {
                    setActive()
                    // post-dial: «;» waits for the person's «Invia»
                    number.substringAfter(';', "").takeIf { it.isNotEmpty() }?.let { setPostDialWait(it) }
                }
            }
        }
        Sim.live += this
    }

    override fun onAnswer() { setActive() }
    override fun onReject() = end(DisconnectCause.REJECTED)
    override fun onDisconnect() = end(DisconnectCause.LOCAL)
    override fun onAbort() = end(DisconnectCause.CANCELED)
    override fun onHold() { setOnHold() }
    override fun onUnhold() { setActive() }
    override fun onPlayDtmfTone(c: Char) { android.util.Log.i("EriSim", "DTMF $c") }

    fun end(code: Int) {
        setDisconnected(DisconnectCause(code))
        Sim.live -= this
        destroy()
    }
}

class SimConnectionService : ConnectionService() {
    override fun onCreateIncomingConnection(account: PhoneAccountHandle?, request: ConnectionRequest): Connection =
        SimConnection(request.extras?.let {
            @Suppress("DEPRECATION") it.getParcelable<Uri>(TelecomManager.EXTRA_INCOMING_CALL_ADDRESS)?.schemeSpecificPart
        } ?: "+15550100", incoming = true)

    override fun onCreateOutgoingConnection(account: PhoneAccountHandle?, request: ConnectionRequest): Connection =
        SimConnection(request.address?.schemeSpecificPart ?: "+15550100", incoming = false)

    override fun onConference(a: Connection, b: Connection) {
        val conf = object : Conference(Sim.handle(this@SimConnectionService)) {
            override fun onDisconnect() { connections.toList().forEach { (it as? SimConnection)?.end(DisconnectCause.LOCAL) }; setDisconnected(DisconnectCause(DisconnectCause.LOCAL)); destroy() }
            override fun onSeparate(connection: Connection) { removeConnection(connection) }
            override fun onHold() { setOnHold() }
            override fun onUnhold() { setActive() }
        }
        conf.connectionCapabilities = Connection.CAPABILITY_HOLD or Connection.CAPABILITY_SUPPORT_HOLD or Connection.CAPABILITY_MUTE or
            Connection.CAPABILITY_SEPARATE_FROM_CONFERENCE or Connection.CAPABILITY_DISCONNECT_FROM_CONFERENCE
        conf.addConnection(a); conf.addConnection(b)
        a.setActive(); b.setActive(); conf.setActive()
        addConference(conf)
    }
}

class SimulatorActivity : ComponentActivity() {
    // p2.8 (SPEC §189.30): re-read at every resume — the person comes back from Settings
    private var enabled by mutableStateOf<Boolean?>(null)
    private var refused by mutableStateOf(false)
    private var isDefault by mutableStateOf(false)
    private var roleAvailable by mutableStateOf(false)
    private val askRole = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { refresh() }

    private fun refresh() {
        enabled = Sim.enabledOrNull(this)
        if (enabled == true) refused = false
        isDefault = RoleGate.isDefault(this)
        roleAvailable = RoleGate.available(this)
    }

    override fun onResume() { super.onResume(); refresh() }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        runCatching { Sim.register(this) }
        refresh()
        setContent {
            BrainAppTheme {
                val c = BrainTheme.colors
                val v = SimulatorGate.view(enabled, refused, isDefault, roleAvailable)
                // explicit background + colours: the page used to inherit Material's black text on the dark window
                Column(Modifier.fillMaxSize().background(c.bg).statusBarsPadding().navigationBarsPadding()
                    .verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 20.dp),
                    verticalArrangement = Arrangement.spacedBy(12.dp)) {
                    Text("Simulatore chiamate", style = BrainType.screenTitle, color = c.t1)
                    Text("Solo nelle build di prova (SPEC §189.23). Chiamate finte che passano da Android come quelle vere: nessuna SIM, nessun costo.",
                        style = BrainType.bodySmall, color = c.t2)
                    if (v.showBackToSamsung) BrainCard {
                        BrainCardHeader("ERI è il telefono predefinito")
                        Spacer(Modifier.height(6.dp))
                        Text("Anche le chiamate VERE ora passano da ERI Telefono. Finita la prova, torna a Samsung: Impostazioni → App predefinite → App telefono → Telefono.",
                            style = BrainType.bodySmall, color = c.rose)
                        Spacer(Modifier.height(10.dp))
                        BrainButton("Torna a Samsung", { runCatching { startActivity(RoleGate.manageDefaultsIntent()) } })
                    }
                    if (v.showEnableSteps) BrainCard {
                        BrainCardHeader("Prima attiva l'account «ERI simulatore»")
                        Spacer(Modifier.height(6.dp))
                        listOf(
                            "1. Tocca «Apri Account per le chiamate» qui sotto",
                            "2. Su Samsung: «Account per le chiamate» o «Tutti gli account per le chiamate»",
                            "3. Attiva l'interruttore di «ERI simulatore»",
                            "4. Torna qui: i pulsanti si accendono da soli",
                        ).forEach { Text(it, style = BrainType.bodySmall, color = c.t1) }
                        Spacer(Modifier.height(10.dp))
                        BrainButton("Apri Account per le chiamate", ::openAccounts)
                    } else if (enabled == true) {
                        Text("Account «ERI simulatore» attivo", style = BrainType.meta, color = c.aqua)
                    }
                    BrainCard {
                        BrainCardHeader("Quale schermata vedrai")
                        Spacer(Modifier.height(6.dp))
                        Text(if (isDefault) "ERI è il predefinito: le chiamate simulate si aprono sulla schermata di ERI."
                            else "Android mostra ogni chiamata sulla schermata dell'app telefono PREDEFINITA, chiunque l'abbia creata. Finché il predefinito è Samsung, vedrai la schermata di Samsung.",
                            style = BrainType.bodySmall, color = c.t2)
                        if (v.showTryAsDefault) {
                            Spacer(Modifier.height(10.dp))
                            BrainButton("Prova come telefono predefinito", {
                                RoleGate.requestIntent(this@SimulatorActivity)?.let { runCatching { askRole.launch(it) } }
                            }, filled = false)
                            Spacer(Modifier.height(4.dp))
                            Text("Durante la prova anche le chiamate vere arrivano su ERI. Per tornare indietro c'è «Torna a Samsung».",
                                style = BrainType.meta, color = c.t3)
                        }
                    }
                    BrainCard {
                        BrainCardHeader("Scenari")
                        Spacer(Modifier.height(10.dp))
                        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            B("Chiamata in arrivo", v.scenariosEnabled) { Sim.incoming(this@SimulatorActivity, "+15550101") }
                            B("Seconda chiamata (avviso di chiamata)", v.scenariosEnabled) { Sim.incoming(this@SimulatorActivity, "+15550102") }
                            B("In uscita con toni (;1234#)", v.scenariosEnabled) { Sim.outgoing(this@SimulatorActivity, "+15550103;1234#", true) }
                            B("In uscita «con quale SIM?»", v.scenariosEnabled) { Sim.outgoing(this@SimulatorActivity, "+15550104", false) }
                            B("Chiusura dall'altra parte", true) { Sim.remoteHangUp() }
                        }
                        if (!v.scenariosEnabled) {
                            Spacer(Modifier.height(6.dp))
                            Text("Disattivati finché l'account non è attivo.", style = BrainType.meta, color = c.t3)
                        }
                    }
                    BrainCard {
                        BrainCardHeader("Prova di sicurezza")
                        Spacer(Modifier.height(10.dp))
                        B("Arresto anomalo dell'app (G1)", true) { throw RuntimeException(CRASH) }
                    }
                }
            }
        }
    }

    private fun openAccounts() {
        runCatching { startActivity(Intent(TelecomManager.ACTION_CHANGE_PHONE_ACCOUNTS)) }
            .onFailure { runCatching { startActivity(Intent(android.provider.Settings.ACTION_SETTINGS)) } }
    }

    @Composable
    private fun B(label: String, enabled: Boolean, onClick: () -> Unit) {
        BrainButton(label, {
            runCatching(onClick).onFailure {
                if (it is RuntimeException && it.message == CRASH) throw it
                if (SimulatorGate.isNotEnabled(it)) { refused = true; refresh() }
                else Toast.makeText(this, it.message ?: it.javaClass.simpleName, Toast.LENGTH_LONG).show()
            }
        }, filled = false, enabled = enabled, modifier = Modifier.fillMaxWidth())
    }

    private companion object { const val CRASH = "ERI simulator crash test" }
}
