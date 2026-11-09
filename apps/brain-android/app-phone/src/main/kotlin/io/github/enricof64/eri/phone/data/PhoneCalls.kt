package io.github.enricof64.eri.phone.data

import android.Manifest
import android.annotation.SuppressLint
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.core.net.toUri
import android.telecom.TelecomManager
import android.telephony.TelephonyManager
import android.util.Log
import io.github.enricof64.eri.phone.domain.CallChannel
import io.github.enricof64.eri.phone.domain.DialAction
import io.github.enricof64.eri.phone.domain.DialPlan

/**
 * Places calls THROUGH THE SYSTEM (SPEC §189, P1): ERI Telefono is a secondary
 * dialer, the in-call screen stays the phone's own (Samsung's on the Fold, with
 * its recorder). Cellular = TelecomManager.placeCall (same as ACTION_CALL);
 * emergency numbers always go to the system dialer pre-filled.
 */
class PhoneCalls(context: Context, private val provider: PhoneProvider) {
    private val app = context.applicationContext

    /** What happened, for a toast / the after-call sheet. */
    sealed interface Outcome {
        data class Placed(val action: DialAction) : Outcome
        data class Failed(val reason: String) : Outcome
    }

    fun isEmergency(number: String): Boolean = runCatching {
        (app.getSystemService(Context.TELEPHONY_SERVICE) as TelephonyManager).isEmergencyNumber(number)
    }.getOrDefault(false)

    fun plan(number: String, channel: CallChannel): DialAction = DialPlan.plan(
        number = number,
        channel = channel,
        isEmergency = isEmergency(number),
        canCall = provider.has(Manifest.permission.CALL_PHONE),
        installed = provider.installedWhatsApps(),
        voipRow = { pkg -> provider.whatsAppVoipRow(pkg, number) },
    )

    @SuppressLint("MissingPermission") // checked by the plan (prefillOnly = no CALL_PHONE)
    fun execute(action: DialAction): Outcome = try {
        when (action) {
            is DialAction.Emergency -> start(Intent(Intent.ACTION_DIAL, tel(action.number)))
            is DialAction.Cellular ->
                if (action.prefillOnly) start(Intent(Intent.ACTION_DIAL, tel(action.number)))
                else (app.getSystemService(Context.TELECOM_SERVICE) as TelecomManager).placeCall(tel(action.number), null)
            is DialAction.WhatsAppVoip -> start(
                Intent(Intent.ACTION_VIEW).setDataAndType(provider.voipRowUri(action.dataId), provider.mimeOf(action.dataId))
                    .setPackage(action.packageName),
            )
            is DialAction.WhatsAppChat -> start(
                Intent(Intent.ACTION_VIEW, "https://wa.me/${action.digits}".toUri()).apply { action.packageName?.let { setPackage(it) } },
            )
            is DialAction.Invalid -> return Outcome.Failed("invalid")
        }
        Outcome.Placed(action)
    } catch (e: ActivityNotFoundException) {
        Log.w(TAG, "no app for ${action::class.simpleName}", e); Outcome.Failed("no_app")
    } catch (e: SecurityException) {
        Log.w(TAG, "call refused", e); Outcome.Failed("permission")
    }

    private fun tel(number: String): Uri = Uri.fromParts("tel", number, null)

    private fun start(i: Intent) = app.startActivity(i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))

    companion object { private const val TAG = "EriPhone" }
}
