// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat

import android.app.Activity
import android.os.Bundle

/**
 * The door for «call the assistant» from the other apps of the family (ERI Telefono's pinned Favourites row):
 * opens ERI Chat's voice mode on a new chat, exactly what its widget microphone does. Exported only behind
 * the family signature permission (see the manifest), so no third-party app can start the microphone; the
 * [NewChatGuard] nonce stays private to ERI Chat's own intents, this trampoline builds one. No UI of its own.
 */
class VoiceCallActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (intent?.action == ACTION) {
            startActivity(MainActivity.newChatIntent(this, voice = true, fromDoor = true))
        }
        finish()
    }

    companion object {
        const val ACTION = "io.github.enricof64.eri.action.START_VOICE_CALL"
    }
}
