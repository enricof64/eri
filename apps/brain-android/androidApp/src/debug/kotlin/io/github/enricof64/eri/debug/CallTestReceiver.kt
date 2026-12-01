// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.debug

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.telephony.TelephonyManager
import android.util.Log
import io.github.enricof64.eri.calls.CallStateReceiver
import io.github.enricof64.eri.calls.CallerCard
import io.github.enricof64.eri.calls.CallsCore
import io.github.enricof64.eri.calls.CallsWork
import io.github.enricof64.eri.calls.RecordingsScanner
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.calls.CallDirection
import kotlinx.coroutines.launch

/**
 * SOLO debug: P7 senza telefonate vere (emulatore).
 *
 *   adb shell am broadcast -n io.github.enricof64.eri.debug/io.github.enricof64.eri.debug.CallTestReceiver --es action card --es number +33639980001 [--ez out true]
 *   adb shell am broadcast -n io.github.enricof64.eri.debug/io.github.enricof64.eri.debug.CallTestReceiver --es action hide
 *   adb shell am broadcast -n io.github.enricof64.eri.debug/io.github.enricof64.eri.debug.CallTestReceiver --es action state --es state RINGING --es number +33639980001
 *   adb shell am broadcast -n io.github.enricof64.eri.debug/io.github.enricof64.eri.debug.CallTestReceiver --es action index
 *   adb shell am broadcast -n io.github.enricof64.eri.debug/io.github.enricof64.eri.debug.CallTestReceiver --es action scan
 *   adb logcat -s BrainCalls
 *
 * `card` mostra la scheda anche con l'interruttore spento; `state` simula il
 * broadcast PHONE_STATE (RINGING/OFFHOOK/IDLE) con le regole vere del receiver;
 * `scan` fa un giro dell'importatore subito (cartella e impostazioni vere).
 */
class CallTestReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val ctx = context.applicationContext
        val number = intent.getStringExtra("number")
        when (intent.getStringExtra("action")) {
            "card" -> CallerCard.show(ctx, number ?: return, if (intent.getBooleanExtra("out", false)) CallDirection.OUT else CallDirection.IN)
            "hide" -> CallerCard.hide(ctx)
            "state" -> {
                val st = when (intent.getStringExtra("state")?.uppercase()) {
                    "RINGING" -> TelephonyManager.EXTRA_STATE_RINGING
                    "OFFHOOK" -> TelephonyManager.EXTRA_STATE_OFFHOOK
                    else -> TelephonyManager.EXTRA_STATE_IDLE
                }
                CallStateReceiver.handle(ctx, st, number)
            }
            "index" -> ctx.container.appScope.launch {
                Log.i(CallsCore.TAG, "prova: indice → ${CallsCore.syncIndex(ctx)} voci")
            }
            "scan" -> ctx.container.appScope.launch {
                Log.i(CallsCore.TAG, "prova: scansione → ${RecordingsScanner.scan(ctx)}")
            }
            "work" -> CallsWork.scanSoon(ctx)
            else -> Log.w(CallsCore.TAG, "prova: azione sconosciuta")
        }
    }
}
