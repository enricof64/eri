// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.data

import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager

/**
 * The Favourites row of the assistant: a direct VOICE chat with it, run by ERI Chat (the same voice
 * mode its widget microphone and shortcut open). An explicit [Intent] to ERI Chat's `VoiceCallActivity`,
 * guarded on its side by the family signature permission (only ERI apps can send it), same shape as
 * [EriPill] and [EriMessaggiLink]: explicit component, package visibility checked with `resolveActivity`.
 * Only the FALLBACK now: with an account on this phone the call runs inside ERI Telefono (assistantcall package);
 * this door is used when the phone has no account but ERI Chat is installed.
 */
object EriChatCall {
    private const val ACTIVITY = "io.github.enricof64.eri.chat.VoiceCallActivity"
    const val ACTION_START_VOICE_CALL = "io.github.enricof64.eri.action.START_VOICE_CALL"

    private fun build(chatPackage: String): Intent =
        Intent(ACTION_START_VOICE_CALL).setComponent(ComponentName(chatPackage, ACTIVITY)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)

    /** `null` when ERI Chat (or a version with the voice-call door) is not installed: the caller then explains it. */
    fun intent(context: Context, chatPackage: String): Intent? =
        build(chatPackage).takeIf { runCatching { context.packageManager.resolveActivity(it, PackageManager.MATCH_DEFAULT_ONLY) != null }.getOrDefault(false) }
}
