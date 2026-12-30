// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.sync

import android.content.Context
import io.github.enricof64.eri.files.DeviceLabel
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.boolean
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put

/** Where the sync folder and its settings are kept. No secret in it: the device token stays in the profile store. */
interface SyncPrefs {
    fun get(key: String): String?
    fun put(key: String, value: String?)
}

class AndroidSyncPrefs(context: Context) : SyncPrefs {
    private val p = context.getSharedPreferences("archive-sync", Context.MODE_PRIVATE)
    override fun get(key: String): String? = p.getString(key, null)
    override fun put(key: String, value: String?) { p.edit().apply { if (value == null) remove(key) else putString(key, value) }.apply() }
}

/** One sync folder for now (Downloads); the list of several comes with the screens of A7. */
class SyncStore(private val prefs: SyncPrefs) {
    fun folder(): SyncFolder? = prefs.get(FOLDER)?.let { t ->
        runCatching {
            val o = Json.parseToJsonElement(t).jsonObject
            SyncFolder(o.str("dir"), o.str("space"), o.str("device"), o.str("profile"), o.str("label").ifEmpty { DeviceLabel.ANDROID }, o.str("state"))
        }.getOrNull()?.takeIf { it.dir.isNotEmpty() && it.space.isNotEmpty() }
    }

    fun save(f: SyncFolder, adopt: Boolean) {
        prefs.put(FOLDER, buildJsonObject { put("dir", f.dir); put("space", f.space); put("device", f.device); put("profile", f.profileId); put("label", f.label); put("state", f.stateDir) }.toString())
        prefs.put(ADOPT, adopt.toString())
    }

    /** The first pass of a folder that already holds files: they are the person's. Cleared once a pass has run. */
    fun adopt(): Boolean = prefs.get(ADOPT) == "true"
    fun adoptDone() = prefs.put(ADOPT, "false")

    fun settings(): SyncSettings = prefs.get(SETTINGS)?.let { t ->
        runCatching {
            val o = Json.parseToJsonElement(t).jsonObject
            SyncSettings(o["wifiOnly"]?.jsonPrimitive?.boolean ?: true, o["chargingOnly"]?.jsonPrimitive?.boolean ?: false, o["largeFilesOnWifi"]?.jsonPrimitive?.boolean ?: true)
        }.getOrNull()
    } ?: SyncSettings()

    fun saveSettings(s: SyncSettings) =
        prefs.put(SETTINGS, buildJsonObject { put("wifiOnly", s.wifiOnly); put("chargingOnly", s.chargingOnly); put("largeFilesOnWifi", s.largeFilesOnWifi) }.toString())

    /** Unpair. The files stay where they are, on the phone and on the server. */
    fun remove() { prefs.put(FOLDER, null); prefs.put(ADOPT, null) }

    private fun JsonObject.str(k: String) = this[k]?.jsonPrimitive?.content.orEmpty()

    private companion object {
        const val FOLDER = "folder"
        const val ADOPT = "adopt"
        const val SETTINGS = "settings"
    }
}
