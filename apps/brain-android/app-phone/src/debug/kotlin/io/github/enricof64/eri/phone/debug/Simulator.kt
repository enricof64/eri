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
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.ui.theme.BrainAppTheme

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

    fun enabled(ctx: Context): Boolean = runCatching {
        ctx.getSystemService(TelecomManager::class.java).getPhoneAccount(handle(ctx))?.isEnabled == true
    }.getOrDefault(false)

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
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        runCatching { Sim.register(this) }
        setContent {
            BrainAppTheme {
                Column(Modifier.fillMaxSize().statusBarsPadding().verticalScroll(rememberScrollState()).padding(20.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Text("Simulatore chiamate (debug, SPEC §189.23 G25)")
                    Text(if (Sim.enabled(this@SimulatorActivity)) "Account «ERI simulatore» attivo" else "Attiva «ERI simulatore» in Account per le chiamate")
                    B("Apri Account per le chiamate") { startActivity(Intent(TelecomManager.ACTION_CHANGE_PHONE_ACCOUNTS)) }
                    B("Chiamata in arrivo") { Sim.incoming(this@SimulatorActivity, "+15550101") }
                    B("Seconda chiamata in arrivo (avviso di chiamata)") { Sim.incoming(this@SimulatorActivity, "+15550102") }
                    B("Chiamata in uscita con toni (;1234#)") { Sim.outgoing(this@SimulatorActivity, "+15550103;1234#", true) }
                    B("Chiamata in uscita «con quale SIM?»") { Sim.outgoing(this@SimulatorActivity, "+15550104", false) }
                    B("Chiusura dall'altra parte") { Sim.remoteHangUp() }
                    B("Arresto anomalo dell'app (prova di sicurezza G1)") { throw RuntimeException("ERI simulator crash test") }
                }
            }
        }
    }

    @androidx.compose.runtime.Composable
    private fun B(label: String, onClick: () -> Unit) {
        OutlinedButton(onClick = {
            runCatching(onClick).onFailure {
                if (it is RuntimeException && it.message == "ERI simulator crash test") throw it
                Toast.makeText(this, it.message ?: it.javaClass.simpleName, Toast.LENGTH_LONG).show()
            }
        }) { Text(label) }
    }
}
