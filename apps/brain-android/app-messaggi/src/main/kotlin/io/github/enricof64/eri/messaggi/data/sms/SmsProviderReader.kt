// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data.sms

import io.github.enricof64.eri.messaggi.domain.sms.LocalSmsMessage

/** Where local SMS come from. The real one is [ContentResolverSmsReader]; tests use a fake. */
interface SmsProviderReader {
    /** The most recent [smsLimit] SMS and [mmsLimit] MMS, any order. Never throws: a provider that
     * cannot be read (permission revoked meanwhile, OEM quirk) answers an empty list. */
    fun readRecent(smsLimit: Int, mmsLimit: Int): List<LocalSmsMessage>

    /** Every message of one provider thread (a thread opened by the person). */
    fun readThread(threadId: Long): List<LocalSmsMessage>
}

/** "The provider changed" signal. The real one is a `ContentObserver`; tests call it by hand. */
interface ProviderChangeSource {
    /** Starts listening; the returned function stops it. */
    fun register(onChange: () -> Unit): () -> Unit
}
