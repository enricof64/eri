// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.push

import io.github.enricof64.eri.core.push.AppPushService
import io.github.enricof64.eri.core.push.PushConfig
import io.github.enricof64.eri.core.push.PushController
import io.github.enricof64.eri.phone.carcall.AssistantIncoming
import io.github.enricof64.eri.phone.data.PhoneDeviceId
import io.github.enricof64.eri.phone.phoneContainer
import io.github.enricof64.eri.shared.push.PushApp
import io.github.enricof64.eri.shared.push.PushMessage

/**
 * ERI Phone's own UnifiedPush registration (`app = "phone"`, SPEC 1006): the server rings only registrations of this app, and only for
 * the assistant's incoming call. One instance per profile, with encryption keys (the shared registrar), exactly like ERI Chat's.
 */
object PhonePushManager : PushController({ ctx ->
    val app = ctx.phoneContainer
    PushConfig(
        app = PushApp.PHONE, label = "ERI Phone", prefsName = "phone_push", logTag = "PhonePush",
        profiles = app.profiles, http = app.http, scope = app.scope, deviceId = { PhoneDeviceId.get(ctx) },
    )
})

/** The UnifiedPush receiver of ERI Phone: an incoming assistant call, nothing else. */
class PhonePushService : AppPushService() {
    override val push: PushController get() = PhonePushManager
    override val logTag = "PhonePush"

    override fun onAssistantCall(msg: PushMessage, instance: String, decrypted: Boolean) {
        AssistantIncoming.onPush(applicationContext, msg, instance, decrypted)
    }

    /** This app takes no notifications: the server sends it only calls. Anything else is dropped. */
    override fun onPush(msg: PushMessage, instance: String) {
        android.util.Log.i(logTag, "push of type ${msg.type} ignored: ERI Phone takes only the assistant's calls")
    }
}
