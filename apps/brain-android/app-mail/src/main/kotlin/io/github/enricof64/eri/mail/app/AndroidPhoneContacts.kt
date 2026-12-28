// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail.app

import android.Manifest
import android.content.pm.PackageManager
import android.provider.ContactsContract
import io.github.enricof64.eri.mail.ContactSuggestion
import io.github.enricof64.eri.mailui.PhoneContacts
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * The phone's address book for recipient suggestions. Read only and on demand: the permission is asked when the person taps «Suggest from phone
 * contacts» in the composer, and what is typed is matched on the phone: the query never goes to the server from here.
 */
internal class AndroidPhoneContacts(private val activity: MainActivity) : PhoneContacts {
    private var pending: ((Boolean) -> Unit)? = null

    override fun granted(): Boolean = activity.checkSelfPermission(Manifest.permission.READ_CONTACTS) == PackageManager.PERMISSION_GRANTED

    override fun request(onResult: (Boolean) -> Unit) {
        if (granted()) { onResult(true); return }
        pending = onResult
        activity.requestPermissions(arrayOf(Manifest.permission.READ_CONTACTS), MainActivity.REQ_CONTACTS)
    }

    fun onPermissionResult(ok: Boolean) { pending?.invoke(ok); pending = null }

    override suspend fun search(q: String): List<ContactSuggestion> {
        if (!granted()) return emptyList()
        val like = "%" + q.trim().take(80).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        return withContext(Dispatchers.IO) {
            val out = LinkedHashMap<Long, Pair<String, MutableList<String>>>()
            val cols = arrayOf(ContactsContract.CommonDataKinds.Email.CONTACT_ID, ContactsContract.CommonDataKinds.Email.DISPLAY_NAME_PRIMARY, ContactsContract.CommonDataKinds.Email.ADDRESS)
            val sel = "${ContactsContract.CommonDataKinds.Email.DISPLAY_NAME_PRIMARY} LIKE ? ESCAPE '\\' OR ${ContactsContract.CommonDataKinds.Email.ADDRESS} LIKE ? ESCAPE '\\'"
            activity.contentResolver.query(ContactsContract.CommonDataKinds.Email.CONTENT_URI, cols, sel, arrayOf(like, like), "${ContactsContract.CommonDataKinds.Email.DISPLAY_NAME_PRIMARY} COLLATE NOCASE")?.use { c ->
                var rows = 0
                while (c.moveToNext() && rows < 60) {
                    rows++
                    val addr = c.getString(2)?.trim().orEmpty()
                    if (addr.isEmpty()) continue
                    val entry = out.getOrPut(c.getLong(0)) { (c.getString(1)?.trim().orEmpty()) to mutableListOf() }
                    if (addr !in entry.second && entry.second.size < 5) entry.second += addr
                }
            }
            out.values.map { (name, addrs) -> ContactSuggestion(name, addrs) }.take(8)
        }
    }
}
