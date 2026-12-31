// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.domain

/**
 * What the keypad's video button does. The slot is always drawn so the action row never moves; it is only live when
 * the server offers video calls (default off, also offline).
 */
enum class VideoKeypadAction {
    /** Server does not offer video calls: the greyed placeholder. */
    DISABLED,

    /** No number typed: create a call and open the host page. */
    START,

    /** A number is typed: create a call and send the guest link to that number. */
    INVITE;

    companion object {
        fun of(videoEnabled: Boolean, number: String): VideoKeypadAction = when {
            !videoEnabled -> DISABLED
            number.isBlank() -> START
            else -> INVITE
        }
    }
}
