// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update

/** What the screen needs from the profile: the two addresses, a way to ask one of them, a way to store the files one. The app implements it over its profile store. */
interface FilesAddressStore {
    /** The brain-assist address of the profile: the files address is derived from it when the profile has none of its own. */
    val serverUrl: String
    /** The profile's own files address (`Profile.filesUrl`), or null. */
    val filesUrl: String?
    /** Asks the files server that [filesUrl] (null = the derived one) resolves to. */
    suspend fun test(filesUrl: String?): ConnectionResult
    /** Stores [filesUrl]; null clears it (the derived address applies again). */
    suspend fun save(filesUrl: String?)
}

data class AddressUi(
    val input: String = "",
    val address: FilesAddress = FilesAddress.Unset,
    /** The address that will be used if saved (the derived one for an empty field). */
    val resolved: String? = null,
    val testing: Boolean = false,
    /** The result for EXACTLY the text in [input]: editing the text drops it. */
    val result: ConnectionResult? = null,
    val saved: Boolean = false,
) {
    /** Save is offered when the address is valid and was answered by a files server with this token; an empty field (back to the derived address) is always allowed. */
    val canSave: Boolean get() = address is FilesAddress.Valid && result is ConnectionResult.Ok
    /** An address that could not be asked right now (offline, a server error) may be kept on purpose, never a wrong host or a rejected token. */
    val canSaveUntested: Boolean get() = address is FilesAddress.Valid && (result is ConnectionResult.Unreachable || result is ConnectionResult.ServerError)
}

/**
 * The state holder of the "files server" screen: validates what is typed ([FilesAddressRules]), asks the server ([FilesAddressStore.test])
 * and saves only what a files server accepted. A wrong host or a refused token can never be saved from here.
 */
class FilesAddressController(private val store: FilesAddressStore) {
    private val _state = MutableStateFlow(initial())
    val state: StateFlow<AddressUi> = _state.asStateFlow()

    private fun initial(): AddressUi {
        val own = store.filesUrl.orEmpty()
        return AddressUi(input = own, address = FilesAddressRules.check(own), resolved = FilesEndpoint.resolve(store.serverUrl, store.filesUrl))
    }

    /** True when the profile has an address of its own to clear. */
    val hasOwn: Boolean get() = !store.filesUrl.isNullOrBlank()

    fun edit(text: String) {
        val a = FilesAddressRules.check(text)
        _state.value = AddressUi(
            input = text, address = a,
            resolved = when (a) { is FilesAddress.Valid -> a.url; FilesAddress.Unset -> FilesEndpoint.resolve(store.serverUrl, null); is FilesAddress.Invalid -> null },
        )
    }

    /** Asks the server. An address that is not valid is never sent anywhere. */
    suspend fun test() {
        val a = _state.value.address
        if (a is FilesAddress.Invalid) return
        val asked = _state.value.input
        _state.update { it.copy(testing = true, result = null) }
        val r = store.test((a as? FilesAddress.Valid)?.url)
        // the person kept typing while it was asked: that answer is for another text
        _state.update { if (it.input == asked) it.copy(testing = false, result = r) else it }
    }

    /** Saves the typed address after a successful test; false when it may not be saved. */
    suspend fun save(untested: Boolean = false): Boolean {
        val s = _state.value
        val a = s.address as? FilesAddress.Valid ?: return false
        if (!(s.canSave || (untested && s.canSaveUntested))) return false
        store.save(a.url)
        _state.update { it.copy(saved = true) }
        return true
    }

    /** Back to the derived address. No test needed: it is what a profile without an address has always used. */
    suspend fun clear() {
        store.save(null)
        _state.value = AddressUi(resolved = FilesEndpoint.resolve(store.serverUrl, null), saved = true)
    }
}
