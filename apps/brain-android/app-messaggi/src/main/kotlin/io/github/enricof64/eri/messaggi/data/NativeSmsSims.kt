// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PackageManager
import android.telephony.SubscriptionManager
import io.github.enricof64.eri.messaggi.domain.ComposerChannel

/**
 * The active SIMs this device can send a native SMS from (Obj 2) — `app-messaggi` cannot depend
 * on `app-phone` (separate modules, this is a small enough query to duplicate rather than pull in
 * a whole sibling app, same call `AndroidContactNameResolver`'s own doc already makes for the
 * contacts query), so this is a deliberately smaller version of what `app-phone`'s
 * `PhoneCalls.simSources()` does: no `TelecomManager`/`PhoneAccount` merging (that is about which
 * SIM a *call* uses), just `SubscriptionManager.getActiveSubscriptionInfoList()` — exactly what
 * `SmsManager.createForSubscriptionId(subId)` needs.
 *
 * [SubscriptionInfo.getCountryIso] is the SIM's own network/carrier-reported country — unlike
 * `app-phone` (which never needed this: it only lists SIMs for the owner to pick from, it does not
 * have to *guess* which one is "the Italian one"), the composer's "SMS IT (solo SMS)" chip needs
 * exactly this to find the right SIM without asking.
 */
object NativeSmsSims {
    data class Candidate(val subscriptionId: Int, val label: String, val countryIso: String?)

    @SuppressLint("MissingPermission") // checked below
    fun active(context: Context): List<Candidate> {
        if (context.checkSelfPermission(Manifest.permission.READ_PHONE_STATE) != PackageManager.PERMISSION_GRANTED) return emptyList()
        val sm = context.getSystemService(SubscriptionManager::class.java) ?: return emptyList()
        return runCatching { sm.activeSubscriptionInfoList }.getOrNull().orEmpty().map { info ->
            val carrier = info.carrierName?.toString()?.trim().orEmpty()
            val display = info.displayName?.toString()?.trim().orEmpty()
            Candidate(
                subscriptionId = info.subscriptionId,
                label = carrier.ifBlank { display }.ifBlank { "SIM ${info.simSlotIndex + 1}" },
                countryIso = info.countryIso?.trim()?.takeIf { it.isNotEmpty() },
            )
        }
    }

    /** The one [Candidate] whose [Candidate.countryIso] is "it" (case-insensitive) — `null` when
     * no active SIM reports Italy as its country, which is exactly when the composer must grey
     * out "SMS IT (solo SMS)" instead of guessing a wrong SIM. */
    fun italian(candidates: List<Candidate>): Candidate? = candidates.firstOrNull { it.countryIso?.equals("it", ignoreCase = true) == true }

    /**
     * The channel to REPLY on in a conversation read from the phone: the SIM that conversation
     * already used ([preferredSubscriptionId], the provider's `sub_id`) when it is still active,
     * else the Italian SIM, else the first active SIM, else `null` (no SIM / no permission).
     */
    fun channelForThread(context: Context, preferredSubscriptionId: Int?): ComposerChannel.NativeSms? {
        val sims = active(context)
        val pick = sims.firstOrNull { it.subscriptionId == preferredSubscriptionId } ?: italian(sims) ?: sims.firstOrNull() ?: return null
        val label = pick.countryIso?.uppercase()?.takeIf { it.isNotBlank() } ?: pick.label
        return ComposerChannel.NativeSms(pick.subscriptionId, label)
    }

    /** The "SMS IT (solo SMS)" chip option, or `null` when no active SIM is Italian (Obj 2:
     * disable the chip rather than falling back to a guess). */
    fun channel(context: Context): ComposerChannel.NativeSms? {
        val it = italian(active(context)) ?: return null
        return ComposerChannel.NativeSms(it.subscriptionId, "IT")
    }
}
