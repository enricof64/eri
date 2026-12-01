// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.data

import android.content.Context
import androidx.core.content.edit
import io.github.enricof64.eri.phone.domain.AfterCallLedger

/** §189.32: the after-call sheets already handled (this phone only), see [AfterCallLedger]. */
class AfterCallStore(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("after_call", Context.MODE_PRIVATE)

    private fun marks(): Map<String, Long> = prefs.all.mapNotNull { (k, v) -> (v as? Long)?.let { k to it } }.toMap()

    fun handled(number: String, callAtMillis: Long): Boolean = AfterCallLedger.handled(marks(), number, callAtMillis)

    @Synchronized fun mark(number: String, now: Long = System.currentTimeMillis()) {
        val next = AfterCallLedger.mark(marks(), number, now)
        prefs.edit { clear(); next.forEach { (k, v) -> putLong(k, v) } }
    }
}
