// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.today

/**
 * A card under the day that loads and fails on its own: the value (also the last good one while a reload fails), why there
 * is none ([error]), whether it is still [loading], and [hidden] = the service is not set up for this profile (404/403):
 * the card then does not appear, instead of showing an error that is not a fault.
 */
data class Extra<T>(val value: T? = null, val error: String? = null, val loading: Boolean = true, val hidden: Boolean = false) {
    companion object {
        /** A value that is already there (iOS: the card is drawn only when it has one). */
        fun <T> of(value: T): Extra<T> = Extra(value, loading = false)
    }
}
