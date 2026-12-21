// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.data

import android.content.ContentValues
import android.content.Context
import android.provider.BlockedNumberContract
import io.github.enricof64.eri.phone.domain.BlockedForms

/**
 * Blocked numbers (SPEC §189.20): the system's own list (BlockedNumberContract), shared with
 * Samsung Phone and Messages. Only the default dialer (or SMS app, or carrier apps) may read
 * or change it; elsewhere [available] is false and the menus do not show the action.
 */
class Blocker(context: Context) {
    private val app = context.applicationContext

    fun available(): Boolean = runCatching { BlockedNumberContract.canCurrentUserBlockNumbers(app) }.getOrDefault(false) &&
        RoleGate.isDefault(app)

    /** Device regions, most reliable first: network, SIM, locale. Never a fixed country. */
    private fun regions(): List<String> {
        val tm = runCatching { app.getSystemService(Context.TELEPHONY_SERVICE) as? android.telephony.TelephonyManager }.getOrNull()
        return listOfNotNull(
            runCatching { tm?.networkCountryIso }.getOrNull(),
            runCatching { tm?.simCountryIso }.getOrNull(),
            runCatching { app.resources.configuration.locales[0].country }.getOrNull(),
        ).filter { it.isNotBlank() }
    }

    /** Canonical E.164 of [number] (platform libphonenumber for national forms), or null. */
    fun canonical(number: String): String? = BlockedForms.canonical(number, regions(),
        { n, iso -> runCatching { android.telephony.PhoneNumberUtils.formatNumberToE164(n, iso) }.getOrNull() })

    private fun isEmergency(n: String) = io.github.enricof64.eri.phone.domain.EmergencyNumbers.known(n) ||
        runCatching { (app.getSystemService(Context.TELEPHONY_SERVICE) as android.telephony.TelephonyManager).isEmergencyNumber(n) }.getOrDefault(false)

    /** Any spelling of the number counts: the system matches on exact original or on e164. */
    fun isBlocked(number: String): Boolean = available() &&
        BlockedForms.spellings(number, canonical(number)).any { f -> runCatching { BlockedNumberContract.isBlocked(app, f) }.getOrDefault(false) }

    /** G15: an emergency number is never blocked (checked on every form). */
    fun block(number: String): Boolean {
        if (!available()) return false
        val canon = canonical(number)
        val rows = BlockedForms.rowsToBlock(number, canon)
        if (rows.any { isEmergency(it.original) } || (canon != null && isEmergency(canon))) return false
        return rows.map { insert(it) }.any { it }
    }

    private fun insert(r: BlockedForms.Row): Boolean = runCatching {
        app.contentResolver.insert(BlockedNumberContract.BlockedNumbers.CONTENT_URI, ContentValues().apply {
            put(BlockedNumberContract.BlockedNumbers.COLUMN_ORIGINAL_NUMBER, r.original)
            r.e164?.let { put(BlockedNumberContract.BlockedNumbers.COLUMN_E164_NUMBER, it) }
        }) != null
    }.getOrDefault(false)

    private fun stored(): List<Pair<String, String?>> = runCatching {
        val out = ArrayList<Pair<String, String?>>()
        app.contentResolver.query(BlockedNumberContract.BlockedNumbers.CONTENT_URI,
            arrayOf(BlockedNumberContract.BlockedNumbers.COLUMN_ORIGINAL_NUMBER, BlockedNumberContract.BlockedNumbers.COLUMN_E164_NUMBER),
            null, null, null)?.use { c -> while (c.moveToNext()) out += c.getString(0).orEmpty() to c.getString(1) }
        out
    }.getOrDefault(emptyList())

    /** Removes every form that blocks this number, including old rows saved in another spelling. */
    fun unblock(number: String): Boolean {
        if (!available()) return false
        val canon = canonical(number)
        val targets = BlockedForms.spellings(number, canon).toMutableSet()
        if (canon != null) stored().forEach { (orig, e164) -> if (e164 == canon || canonical(orig) == canon) targets += orig }
        return targets.map { t -> runCatching { BlockedNumberContract.unblock(app, t) > 0 }.getOrDefault(false) }.any { it }
    }

    /**
     * One-shot, idempotent migration: for every blocked row not in canonical form, adds the canonical E.164
     * row. Never deletes or changes a row, so existing blocks keep working whatever happens.
     */
    fun migrate() {
        if (!available()) return
        val prefs = app.getSharedPreferences("phone_blocker", Context.MODE_PRIVATE)
        if (prefs.getBoolean("canonical_migrated", false)) return
        val tm = runCatching { app.getSystemService(Context.TELEPHONY_SERVICE) as? android.telephony.TelephonyManager }.getOrNull()
        // roaming: the country guess for national-form rows would be wrong, try again at home
        if (!BlockedForms.canMigrate(runCatching { tm?.networkCountryIso }.getOrNull(), runCatching { tm?.simCountryIso }.getOrNull())) return
        val rows = stored()
        val have = rows.map { it.first }.toMutableSet()
        for ((orig, _) in rows) {
            val add = BlockedForms.migrationRow(orig, canonical(orig), have) ?: continue
            if (isEmergency(add.original)) continue
            if (insert(add)) have += add.original
        }
        prefs.edit().putBoolean("canonical_migrated", true).apply()
    }
}
