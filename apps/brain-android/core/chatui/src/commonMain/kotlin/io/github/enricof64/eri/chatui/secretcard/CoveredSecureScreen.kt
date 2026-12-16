// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui.secretcard

/**
 * What a platform without a «secure window» flag (iOS has no FLAG_SECURE) gives [CoveredSecureScreen]: it can cover the screen with an
 * opaque view and tell when the app is not the active one (the app switcher takes its snapshot then) or when the screen is being
 * recorded or mirrored. All calls come on the main thread.
 */
interface ScreenCoverPlatform {
    /** The app is not active (control centre, app switcher, a call): the system may take a snapshot of the window. */
    val inactive: Boolean

    /** The screen is being recorded, mirrored or AirPlayed. */
    val captured: Boolean

    /** Puts an opaque cover over the window (`true`) or takes it away. Idempotent. */
    fun setCovered(on: Boolean)

    /** Starts telling [onChange] whenever [inactive] or [captured] may have changed. */
    fun watch(onChange: () -> Unit)

    /** Stops what [watch] started. */
    fun unwatch()
}

/**
 * [SecureScreen] for iOS: while a secure card is on screen the window is covered whenever the app is inactive (so the app
 * switcher shows a blank card) or the screen is being captured. A screenshot taken in the foreground cannot be stopped on iOS;
 * the card's values are wiped from memory when it closes. Counted, like Android's window flag: the cover stays while any card needs it.
 */
class CoveredSecureScreen(private val platform: ScreenCoverPlatform) : SecureScreen {
    private var holders = 0

    override fun acquire() {
        if (holders++ == 0) platform.watch(::update)
        update()
    }

    override fun release() {
        if (holders > 0 && --holders == 0) platform.unwatch()
        update()
    }

    private fun update() = platform.setCovered(holders > 0 && (platform.inactive || platform.captured))
}
