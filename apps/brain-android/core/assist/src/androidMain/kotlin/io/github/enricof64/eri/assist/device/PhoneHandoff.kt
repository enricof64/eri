// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist.device

import android.app.Activity
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Handler
import android.os.Looper
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withTimeoutOrNull
import kotlin.coroutines.resume

/**
 * SPEC §189.31: the `call` tool hands the call to ERI Telefono when it is installed, so the
 * contact's channel (WhatsApp / Business / cellular — the server's `phone_contact_channels`)
 * and SIM hold from the pill and from the car. An ordered broadcast to ERI Telefono's
 * `PlaceCallReceiver` (family signature permission); its result code says placed or not and
 * its data is one line for the assistant. Null = ERI Telefono absent or silent: the tool then
 * calls as before (the phone's default app, or the car's dialer).
 */
object PhoneHandoff {
    const val ACTION = "io.github.enricof64.eri.action.PLACE_CALL"
    const val EXTRA_NUMBER = "number"
    const val EXTRA_VIA = "via"
    private const val NO_ANSWER = 0x4E41 // nobody set a result
    private const val TIMEOUT_MS = 12_000L

    data class Answer(val placed: Boolean, val text: String)

    fun installed(context: Context, pkg: String?): Boolean = pkg != null && runCatching {
        context.packageManager.queryBroadcastReceivers(Intent(ACTION).setPackage(pkg), PackageManager.MATCH_DEFAULT_ONLY).isNotEmpty()
    }.getOrDefault(false)

    suspend fun place(context: Context, pkg: String?, number: String, via: String?): Answer? {
        if (!installed(context, pkg)) return null
        val intent = Intent(ACTION).setPackage(pkg).putExtra(EXTRA_NUMBER, number)
            .apply { via?.takeIf { it.isNotBlank() }?.let { putExtra(EXTRA_VIA, it) } }
        return withTimeoutOrNull(TIMEOUT_MS) {
            suspendCancellableCoroutine { cont ->
                val result = object : BroadcastReceiver() {
                    override fun onReceive(c: Context, i: Intent) {
                        val a = when (resultCode) {
                            NO_ANSWER -> null
                            Activity.RESULT_OK -> Answer(true, resultData.orEmpty())
                            else -> Answer(false, resultData.orEmpty())
                        }
                        if (cont.isActive) cont.resume(a)
                    }
                }
                runCatching {
                    context.sendOrderedBroadcast(intent, null, result, Handler(Looper.getMainLooper()), NO_ANSWER, null, null)
                }.onFailure { if (cont.isActive) cont.resume(null) }
            }
        }
    }
}
