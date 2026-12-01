// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.domain

// Stays in :app-phone (same package as the shared domain of :core:phone): it names java.lang.SecurityException, the way the
// Android platform refuses a call; iOS has no such thing (SPEC §541).

/**
 * SDK 37 refuses platform calls the app thought it could make (p2.7: getPhoneAccount threw
 * SecurityException without READ_PHONE_NUMBERS and crashed the app at launch). Every read of
 * the phone's state goes through here: a refusal is logged and becomes «nothing», never a crash.
 */
object Safety {
    /** [block]'s value, or [fallback] when the platform refuses (SecurityException) or fails. */
    inline fun <T> orElse(fallback: T, onError: (Throwable) -> Unit = {}, block: () -> T): T = try {
        block()
    } catch (e: SecurityException) {
        onError(e); fallback
    } catch (e: RuntimeException) {
        onError(e); fallback
    }
}
