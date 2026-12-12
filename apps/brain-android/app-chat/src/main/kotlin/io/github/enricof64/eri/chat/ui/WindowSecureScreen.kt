// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.ui

import android.app.Activity
import android.view.WindowManager
import io.github.enricof64.eri.chatui.secretcard.SecureScreen

/**
 * While a secure card is on the screen (brain-assist SPEC §838) the window is [WindowManager.LayoutParams.FLAG_SECURE]: no screenshot, no
 * screen recording, a blank thumbnail in the recents list. Counted, so two cards on screen release it only when both are gone.
 * Main thread only (composition effects run there).
 */
class WindowSecureScreen(private val activity: Activity) : SecureScreen {
    private var holders = 0

    override fun acquire() {
        if (holders++ == 0) activity.window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
    }

    override fun release() {
        if (holders > 0 && --holders == 0) activity.window.clearFlags(WindowManager.LayoutParams.FLAG_SECURE)
    }
}
