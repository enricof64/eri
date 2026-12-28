// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.carcall

import android.net.Uri
import android.telecom.CallRedirectionService
import android.telecom.PhoneAccountHandle
import android.util.Log
import io.github.enricof64.eri.phone.domain.AssistantCarContact

/**
 * Telecom asks this service about every outgoing call, before any connection is made (needs the call-redirection role; not asked
 * for emergency calls). The assistant contact's reserved number is turned into a VoIP call with the assistant ([AssistantCarCall]);
 * everything else is placed unmodified, untouched. Logcat tag `EriCarCall`.
 */
class AssistantRedirectionService : CallRedirectionService() {
    override fun onPlaceCall(handle: Uri, initialPhoneAccount: PhoneAccountHandle, allowInteractiveResponse: Boolean) {
        val number = handle.schemeSpecificPart
        when (AssistantCarContact.redirect(number, AssistantCarSync.cardNumbers(applicationContext))) {
            AssistantCarContact.Redirect.PASS -> placeCallUnmodified()
            AssistantCarContact.Redirect.HANDLE_AS_ASSISTANT -> {
                // never let the reserved number out: cancel first, whatever happens next
                cancelCall()
                Log.i(TAG, "assistant contact called: redirect to the assistant call")
                AssistantCarCall.start(applicationContext)
            }
        }
    }

    private companion object { const val TAG = "EriCarCall" }
}
