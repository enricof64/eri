// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.data

import android.content.ContentValues
import android.content.Context
import android.provider.BlockedNumberContract

/**
 * Blocked numbers (SPEC §189.20): the system's own list (BlockedNumberContract), shared with
 * Samsung Phone and Messages. Only the default dialer (or SMS app, or carrier apps) may read
 * or change it; elsewhere [available] is false and the menus do not show the action.
 */
class Blocker(context: Context) {
    private val app = context.applicationContext

    fun available(): Boolean = runCatching { BlockedNumberContract.canCurrentUserBlockNumbers(app) }.getOrDefault(false) &&
        RoleGate.isDefault(app)

    fun isBlocked(number: String): Boolean = available() && runCatching { BlockedNumberContract.isBlocked(app, number) }.getOrDefault(false)

    /** G15: an emergency number is never blocked. */
    fun block(number: String): Boolean = available() && !io.github.enricof64.eri.phone.domain.EmergencyNumbers.known(number) &&
        !runCatching { (app.getSystemService(Context.TELEPHONY_SERVICE) as android.telephony.TelephonyManager).isEmergencyNumber(number) }.getOrDefault(false) &&
        runCatching {
        app.contentResolver.insert(BlockedNumberContract.BlockedNumbers.CONTENT_URI,
            ContentValues().apply { put(BlockedNumberContract.BlockedNumbers.COLUMN_ORIGINAL_NUMBER, number) }) != null
    }.getOrDefault(false)

    fun unblock(number: String): Boolean = available() && runCatching { BlockedNumberContract.unblock(app, number) > 0 }.getOrDefault(false)
}
