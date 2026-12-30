// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.remote

import io.github.enricof64.eri.archive.smb.SmbConfig
import io.github.enricof64.eri.archive.smb.SmbPlace
import io.github.enricof64.eri.files.FilesAddress
import io.github.enricof64.eri.files.FilesAddressRules
import io.github.enricof64.eri.shared.profile.KeyValueStorage
import io.github.enricof64.eri.shared.profile.SecretStorage
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put

/** What is wrong with the form of a new place, before any connection is tried. */
enum class PlaceProblem { NAME, ADDRESS, PLAIN_HTTP, USER, SHARE, SMB1, ADMIN_SHARE }

object PlaceForm {
    /** The first problem of a WebDAV place, or null. The address rule is the one of every other address in the app: https always, plain http only on a LAN or VPN. */
    fun checkDav(name: String, address: String, user: String): PlaceProblem? = when {
        name.isBlank() || name.length > 60 -> PlaceProblem.NAME
        user.isBlank() || user.any { it.isISOControl() } -> PlaceProblem.USER
        else -> when (val a = FilesAddressRules.check(address)) {
            is FilesAddress.Valid -> null
            is FilesAddress.Invalid -> if (a.problem == io.github.enricof64.eri.files.AddressProblem.PLAIN_HTTP_OUTSIDE_LAN) PlaceProblem.PLAIN_HTTP else PlaceProblem.ADDRESS
            FilesAddress.Unset -> PlaceProblem.ADDRESS
        }
    }

    /** The first problem of an SMB place (host, share, user), or null. SMB 1 is never offered, so no dialect is asked here. */
    fun checkSmb(name: String, host: String, share: String, user: String): PlaceProblem? {
        if (name.isBlank() || name.length > 60) return PlaceProblem.NAME
        return when (SmbConfig.check(SmbPlace(host.trim(), share.trim(), user.trim()))) {
            null -> null
            io.github.enricof64.eri.archive.smb.SmbConfigProblem.BAD_HOST -> PlaceProblem.ADDRESS
            io.github.enricof64.eri.archive.smb.SmbConfigProblem.BAD_SHARE -> PlaceProblem.SHARE
            io.github.enricof64.eri.archive.smb.SmbConfigProblem.ADMIN_SHARE -> PlaceProblem.ADMIN_SHARE
            io.github.enricof64.eri.archive.smb.SmbConfigProblem.NO_USER -> PlaceProblem.USER
            io.github.enricof64.eri.archive.smb.SmbConfigProblem.SMB1_REFUSED -> PlaceProblem.SMB1
        }
    }

    /** The address a WebDAV place stores: the normalised form, without a trailing slash. */
    fun davAddress(address: String): String? = (FilesAddressRules.check(address) as? FilesAddress.Valid)?.url
}

/**
 * The places the person added (spec 1000.2, screen 8): a list in plain storage and one secret each in the Keystore. The password is
 * never in the list, never logged, and goes when the place does.
 */
class PlaceStore(private val kv: KeyValueStorage, private val secrets: SecretStorage, private val newId: () -> String) {
    fun list(): List<PlaceRecord> = kv.getString(KEY)?.let { t ->
        runCatching {
            Json.parseToJsonElement(t).jsonArray.map { e ->
                val o = e.jsonObject
                PlaceRecord(
                    o["id"]!!.jsonPrimitive.content, PlaceRecord.Kind.valueOf(o["kind"]!!.jsonPrimitive.content), o["name"]!!.jsonPrimitive.content,
                    o["address"]!!.jsonPrimitive.content, o["user"]!!.jsonPrimitive.content, o["share"]?.jsonPrimitive?.content.orEmpty(),
                )
            }
        }.getOrNull()
    }.orEmpty()

    fun get(id: String): PlaceRecord? = list().firstOrNull { it.id == id }

    fun password(id: String): String = secrets.get(secretKey(id)).orEmpty()

    /** Saves a place and its password. The record's id is replaced by a fresh one when it is blank. */
    fun add(record: PlaceRecord, password: String): PlaceRecord {
        val r = if (record.id.isBlank()) record.copy(id = newId()) else record
        secrets.put(secretKey(r.id), password)
        write(list().filterNot { it.id == r.id } + r)
        return r
    }

    fun remove(id: String) {
        secrets.remove(secretKey(id))
        write(list().filterNot { it.id == id })
    }

    /** Signing out of everything: places are not tied to a profile, so they stay. This is the «forget them all» of a wipe. */
    fun removeAll() = list().forEach { remove(it.id) }

    private fun write(l: List<PlaceRecord>) {
        val arr: JsonArray = buildJsonArray {
            l.forEach { r -> add(buildJsonObject { put("id", r.id); put("kind", r.kind.name); put("name", r.name); put("address", r.address); put("user", r.user); put("share", r.share) }) }
        }
        kv.putString(KEY, arr.toString())
    }

    private fun secretKey(id: String) = "place-secret-$id"

    private companion object { const val KEY = "archive-places" }
}
