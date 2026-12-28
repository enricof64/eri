// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.carcall

import android.Manifest
import android.content.ComponentName
import android.content.Context
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Bundle
import android.telecom.Connection
import android.telecom.ConnectionRequest
import android.telecom.ConnectionService
import android.telecom.DisconnectCause
import android.telecom.PhoneAccount
import android.telecom.PhoneAccountHandle
import android.telecom.TelecomManager
import android.util.Log
import androidx.core.content.ContextCompat
import io.github.enricof64.eri.phone.phoneContainerOrNull
import io.github.enricof64.eri.shared.profile.assistantName
import io.github.enricof64.eri.phone.domain.AssistantFavourite

/**
 * A voice call with the assistant as a REAL Telecom call (self-managed PhoneAccount): the system, the car and Bluetooth see a
 * call named after the assistant, route its audio, and send hang-up and mute back to us. It never touches the cellular network:
 * the address is `eri:assistant`, the account has no SIM. Started from [AssistantRedirectionService] (the contact in the car)
 * and, later, from an incoming push. Logcat tag `EriCarCall`.
 */
object AssistantCarCall {
    private const val TAG = "EriCarCall"
    private const val ACCOUNT_ID = "eri-assistant-call"
    private const val SCHEME = "eri"
    private val ADDRESS: Uri = Uri.fromParts(SCHEME, "assistant", null)

    @Volatile internal var connection: AssistantConnection? = null

    fun handle(context: Context): PhoneAccountHandle =
        PhoneAccountHandle(ComponentName(context, AssistantConnectionService::class.java), ACCOUNT_ID)

    private fun label(context: Context): String =
        AssistantFavourite.displayName(context.phoneContainerOrNull?.profiles?.assistantName())

    /** Registers the account (its label is the assistant's current name, so Bluetooth and the car show who it is). */
    private fun register(context: Context): Boolean = runCatching {
        val account = PhoneAccount.builder(handle(context), label(context))
            .setCapabilities(PhoneAccount.CAPABILITY_SELF_MANAGED).setAddress(ADDRESS).addSupportedUriScheme(SCHEME).build()
        context.getSystemService(TelecomManager::class.java).registerPhoneAccount(account)
        true
    }.onFailure { Log.w(TAG, "phone account not registered: ${it.javaClass.simpleName}") }.getOrDefault(false)

    /** Places the call. False (and a notification) when it cannot be: no account, no microphone permission, a call already running. */
    fun start(context: Context): Boolean {
        val ctx = context.applicationContext
        val app = ctx.phoneContainerOrNull
        if (connection != null) { Log.i(TAG, "already in a call with the assistant"); return true }
        if (app == null || app.profiles.state.value.active == null ||
            ctx.checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            Log.w(TAG, "cannot start: no account or no microphone permission")
            AssistantCarNotifications.needsSetup(ctx, label(ctx))
            return false
        }
        if (!register(ctx)) { AssistantCarNotifications.needsSetup(ctx, label(ctx)); return false }
        return runCatching {
            val extras = Bundle().apply { putParcelable(TelecomManager.EXTRA_PHONE_ACCOUNT_HANDLE, handle(ctx)) }
            ctx.getSystemService(TelecomManager::class.java).placeCall(ADDRESS, extras)
            true
        }.onFailure { Log.w(TAG, "placeCall refused: ${it.javaClass.simpleName}") }.getOrDefault(false)
    }

    /** Ends the call from either side (the car's hang-up, the notification, the session failing). Idempotent. */
    fun hangUp(context: Context, cause: Int = DisconnectCause.LOCAL) {
        val c = connection
        connection = null
        AssistantCarCallService.stop(context.applicationContext)
        c?.let { it.setDisconnected(DisconnectCause(cause)); it.destroy() }
    }

    internal fun onConnection(context: Context, c: AssistantConnection) {
        connection = c
        runCatching { ContextCompat.startForegroundService(context, AssistantCarCallService.startIntent(context)) }
            .onFailure { Log.w(TAG, "call service not started: ${it.javaClass.simpleName}"); hangUp(context, DisconnectCause.ERROR) }
    }
}

/** The Telecom side: Telecom binds this when [AssistantCarCall.start] places the call. */
class AssistantConnectionService : ConnectionService() {
    override fun onCreateOutgoingConnection(connectionManagerPhoneAccount: PhoneAccountHandle?, request: ConnectionRequest?): Connection {
        val ctx = applicationContext
        if (AssistantCarCall.connection != null) return Connection.createFailedConnection(DisconnectCause(DisconnectCause.BUSY))
        val c = AssistantConnection(ctx)
        c.setDialing()
        AssistantCarCall.onConnection(ctx, c)
        return c
    }

    override fun onCreateOutgoingConnectionFailed(connectionManagerPhoneAccount: PhoneAccountHandle?, request: ConnectionRequest?) {
        Log.w("EriCarCall", "Telecom refused the call")
        AssistantCarNotifications.needsSetup(applicationContext, AssistantFavourite.displayName(applicationContext.phoneContainerOrNull?.profiles?.assistantName()))
    }
}

internal class AssistantConnection(private val context: Context) : Connection() {
    init {
        connectionProperties = PROPERTY_SELF_MANAGED
        connectionCapabilities = CAPABILITY_MUTE
        audioModeIsVoip = true
        setAddress(Uri.fromParts("eri", "assistant", null), TelecomManager.PRESENTATION_ALLOWED)
        setCallerDisplayName(AssistantFavourite.displayName(context.phoneContainerOrNull?.profiles?.assistantName()), TelecomManager.PRESENTATION_ALLOWED)
    }

    override fun onDisconnect() { Log.i("EriCarCall", "hang-up from the system (car, headset or notification)"); AssistantCarCall.hangUp(context) }
    override fun onAbort() { AssistantCarCall.hangUp(context) }

    @Suppress("OVERRIDE_DEPRECATION", "DEPRECATION")
    override fun onCallAudioStateChanged(state: android.telecom.CallAudioState?) {
        state ?: return
        AssistantCarCallService.current?.setMuted(state.isMuted)
    }
}
