// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.urgentcall

import android.os.Bundle
import android.telecom.Connection
import android.telecom.ConnectionRequest
import android.telecom.ConnectionService
import android.telecom.DisconnectCause
import android.telecom.PhoneAccountHandle
import android.telecom.TelecomManager
import android.util.Log

/** Telecom binds here when [UrgentCallTelecom.addIncoming] reports a ring (`MANAGE_OWN_CALLS`, `BIND_TELECOM_CONNECTION_SERVICE`). */
class UrgentCallConnectionService : ConnectionService() {
    override fun onCreateIncomingConnection(connectionManagerPhoneAccount: PhoneAccountHandle?, request: ConnectionRequest?): Connection {
        val extras: Bundle = request?.extras?.getBundle(TelecomManager.EXTRA_INCOMING_CALL_EXTRAS) ?: request?.extras ?: Bundle()
        val callId = extras.getString(UrgentCallManager.EXTRA_CALL_ID).orEmpty()
        val connection = UrgentCallManager.createConnection(applicationContext, callId)
        if (connection == null) {
            Log.w("UrgentCall", "Telecom asked for a connection nobody is ringing for")
            return Connection.createFailedConnection(DisconnectCause(DisconnectCause.ERROR))
        }
        return connection
    }

    override fun onCreateIncomingConnectionFailed(connectionManagerPhoneAccount: PhoneAccountHandle?, request: ConnectionRequest?) {
        // Telecom refused (another call it cannot hold): the ring is still shown as a notification and still ends like any other
        val extras: Bundle = request?.extras?.getBundle(TelecomManager.EXTRA_INCOMING_CALL_EXTRAS) ?: request?.extras ?: Bundle()
        UrgentCallManager.onTelecomRefused(applicationContext, extras.getString(UrgentCallManager.EXTRA_CALL_ID).orEmpty())
    }
}
