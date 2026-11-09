package io.github.enricof64.eri.phone.data

import android.app.role.RoleManager
import android.content.Context
import android.content.Intent
import android.provider.Settings

/**
 * P2 opt-in (SPEC §189.9): ERI Telefono as the default phone app. Android gives the
 * role only through its own dialog, and gives it back the same way: an app cannot
 * hand the role to Samsung Phone itself, so «Torna a Samsung» opens the system's
 * «App predefinite» page. Checked at every resume: a revoked role silently brings
 * back P1 (secondary dialer), nothing breaks.
 */
object RoleGate {
    fun available(context: Context): Boolean = runCatching {
        context.getSystemService(RoleManager::class.java).isRoleAvailable(RoleManager.ROLE_DIALER)
    }.getOrDefault(false)

    fun isDefault(context: Context): Boolean = runCatching {
        context.getSystemService(RoleManager::class.java).isRoleHeld(RoleManager.ROLE_DIALER)
    }.getOrDefault(false)

    fun requestIntent(context: Context): Intent? = runCatching {
        context.getSystemService(RoleManager::class.java).createRequestRoleIntent(RoleManager.ROLE_DIALER)
    }.getOrNull()

    /** Hybrid mode (§189.12): «App ID chiamante e spam» = ROLE_CALL_SCREENING, Samsung stays the dialer. */
    fun isScreening(context: Context): Boolean = runCatching {
        context.getSystemService(RoleManager::class.java).isRoleHeld(RoleManager.ROLE_CALL_SCREENING)
    }.getOrDefault(false)

    fun screeningRequestIntent(context: Context): Intent? = runCatching {
        val rm = context.getSystemService(RoleManager::class.java)
        if (rm.isRoleAvailable(RoleManager.ROLE_CALL_SCREENING)) rm.createRequestRoleIntent(RoleManager.ROLE_CALL_SCREENING) else null
    }.getOrNull()

    /** The system page where the person picks the default phone app again (Samsung Phone). */
    fun manageDefaultsIntent(): Intent = Intent(Settings.ACTION_MANAGE_DEFAULT_APPS_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
}
