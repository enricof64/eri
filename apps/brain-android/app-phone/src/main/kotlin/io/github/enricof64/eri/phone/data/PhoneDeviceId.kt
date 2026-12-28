// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.data

import android.content.Context
import io.github.enricof64.eri.security.PrefsKeyValueStorage
import java.util.UUID

/** This install's device id (the assistant socket and the push registration use the same one). */
object PhoneDeviceId {
    private const val KEY = "phone.device_id"

    fun get(context: Context): String = PrefsKeyValueStorage(context.applicationContext).let { kv ->
        kv.getString(KEY) ?: UUID.randomUUID().toString().also { kv.putString(KEY, it) }
    }
}
