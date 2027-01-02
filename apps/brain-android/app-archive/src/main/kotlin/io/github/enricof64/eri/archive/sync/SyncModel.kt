// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.sync

import io.github.enricof64.eri.files.DeviceLabel
import io.github.enricof64.eri.files.DownloadsArea
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import kotlinx.serialization.json.Json

/** One folder of the phone paired with one space of ERI Files (spec 1000.8). The token is NOT here: it stays in the profile store. */
/** [profileId]: the profile whose server the folder is paired with; a switch of the active profile never repoints a folder. */
data class SyncFolder(
    val dir: String,
    val space: String,
    val device: String,
    val profileId: String = "",
    /** The badge of this device and the name of its subfolder under the Downloads area of the space (see [DeviceLabel]). */
    val label: String = DeviceLabel.ANDROID,
    /** Where the engine keeps its own files, in the app's private storage: nothing of ours among the person's downloads. */
    val stateDir: String = "",
) {
    /** The folder of the space this phone sends its downloads to. */
    val remoteFolder: String get() = DownloadsArea.folderFor(label, DeviceLabel.ANDROID)
}

/** What the person chose for the sync folder (spec 1000.2, screen 9). Wi-Fi only is the default; nothing else is on by default. */
data class SyncSettings(
    val wifiOnly: Boolean = true,
    val chargingOnly: Boolean = false,
    /**
     * Slice A7: when Wi-Fi only is OFF, a large new file still waits for an unmetered network (a download of a film must not eat the
     * mobile data). On by default, because the person who turned Wi-Fi only off wanted small files, not the film.
     */
    val largeFilesOnWifi: Boolean = true,
)

/** The system's answer to "may a pass run now?", for the rules the person can see. */
enum class RunDecision { RUN, WAIT_WIFI, WAIT_CHARGING, WAIT_BATTERY, WAIT_LARGE }

object SyncRules {
    /** A file at or above this many bytes is «large» for the metered-network rule (50 MB). */
    const val LARGE_BYTES = 50L * 1024 * 1024

    /**
     * Battery low always waits (no wake-ups to drain a phone); the other rules follow the person's settings.
     * [largeFilePending]: the folder holds a large file newer than the last time it was in step (see [SyncPaths.hasLargeSince]); it only
     * matters on a metered network, with Wi-Fi only off.
     */
    fun mayRun(
        s: SyncSettings, unmetered: Boolean, connected: Boolean, charging: Boolean, batteryLow: Boolean, largeFilePending: Boolean = false,
    ): RunDecision = when {
        batteryLow -> RunDecision.WAIT_BATTERY
        s.wifiOnly && !unmetered -> RunDecision.WAIT_WIFI
        !connected -> RunDecision.WAIT_WIFI
        s.chargingOnly && !charging -> RunDecision.WAIT_CHARGING
        s.largeFilesOnWifi && !unmetered && largeFilePending -> RunDecision.WAIT_LARGE
        else -> RunDecision.RUN
    }

    /** The config text for one pass (docs of `eri_sync.h`). [adopt]: the folder already holds files and they are the person's. */
    fun passConfig(f: SyncFolder, url: String, token: String, adopt: Boolean, caFile: String? = null, answer: MassAnswer? = null): String = buildJsonObject {
        // Owner decision 25/12: this phone only SENDS its downloads (`upload-keep`: a file deleted here is never deleted on the server) into `Da sistemare/Downloads/<label>`; other devices' downloads
        // are listed from the server and fetched on tap. Needs the engine of E1 and E6 (a library built before them syncs two-way).
        put("direction", "upload-keep")
        put("folder", f.remoteFolder)
        if (f.stateDir.isNotEmpty()) put("state_dir", f.stateDir)
        put("dir", f.dir)
        put("url", url)
        put("space", f.space)
        put("token", token)
        put("device", f.device)
        put("adopt", adopt)
        if (caFile != null) put("ca_file", caFile)
        // the answer to ONE held set of deletions, by its digest: applied only if the set planned now is exactly that one
        if (answer != null) put(answer.configKey, answer.digest)
    }.toString()
}

/** The states of a folder the engine reports (`status.state`), plus what only the app knows. */
enum class SyncState {
    NEVER, SYNCING, IDLE, WAITING, OFFLINE, REVOKED, ROOT_MISSING, NEEDS_CONFIRMATION, DISK_FULL,
    /** This build has no engine library (a debug build without the native part). */
    NO_ENGINE,
    /** The engine refused to run (a bad config, another pass at work). */
    ERROR;

    companion object {
        fun fromWire(w: String?): SyncState = when (w) {
            "never" -> NEVER
            "syncing" -> SYNCING
            "idle" -> IDLE
            "waiting" -> WAITING
            "offline" -> OFFLINE
            "revoked" -> REVOKED
            "root_missing" -> ROOT_MISSING
            "needs_confirmation" -> NEEDS_CONFIRMATION
            "disk_full" -> DISK_FULL
            else -> WAITING // a state this version does not know is "not done yet", never "in step"
        }
    }
}

/** What a pass left, in the app's terms. */
data class PassResult(
    val state: SyncState,
    val converged: Boolean,
    /** Files waiting for a person. */
    val quarantined: Int = 0,
    /** Files that were in the folder before sync began and the person chose not to send: kept here, never sent, never deleted. */
    val kept: Int = 0,
    /** Files the engine will not touch (a name that cannot exist here). */
    val blocked: Int = 0,
    val errorCode: String? = null,
    /** Unix seconds of the last time the folder was in step, null if never. */
    val lastInStep: Long? = null,
    /** The set of deletions held for a person (state `needs_confirmation`), null when none. */
    val massDelete: MassDelete? = null,
    /** The engine's word on the last answer: `applied`, `stale` or `nothing_held`. Only a hint: see [MassOutcome.of]. */
    val answerResult: String? = null,
) {
    /** Worth another pass soon (the job asks the system to retry), as opposed to done or needing the person. */
    val retry: Boolean get() = state == SyncState.WAITING || state == SyncState.OFFLINE || state == SyncState.SYNCING || errorCode == "busy"

    companion object {
        private val json = Json { ignoreUnknownKeys = true }

        /** Reads the text of `eri_sync_pass` or `eri_sync_status`. Anything unreadable is an error result, never a crash. */
        fun parse(text: String): PassResult {
            val root = runCatching { json.parseToJsonElement(text).jsonObject }.getOrNull()
                ?: return PassResult(SyncState.ERROR, false, errorCode = "unreadable")
            root["error"]?.let { e ->
                return PassResult(SyncState.ERROR, false, errorCode = (e as? JsonObject)?.get("code")?.jsonPrimitive?.contentOrNull ?: "unknown")
            }
            val status = root["status"] as? JsonObject
            fun count(k: String) = (status?.get(k) as? JsonArray)?.size ?: 0
            // the engine's word for «present before the history began, not sent»: not a problem, so not «needs you»
            val held = (status?.get("quarantined") as? JsonArray).orEmpty().mapNotNull { it as? JsonObject }
            val kept = held.count { it["why"]?.jsonPrimitive?.contentOrNull == "no_sync_history" }
            return PassResult(
                state = SyncState.fromWire(status?.get("state")?.jsonPrimitive?.contentOrNull),
                converged = root["converged"]?.jsonPrimitive?.booleanOrNull ?: (status?.get("state")?.jsonPrimitive?.contentOrNull == "idle"),
                quarantined = held.size - kept,
                kept = kept,
                blocked = count("blocked"),
                lastInStep = (status?.get("last_in_step") as? JsonPrimitive)?.contentOrNull?.toLongOrNull(),
                massDelete = if (status?.get("state")?.jsonPrimitive?.contentOrNull == "needs_confirmation") MassDelete.parse(status["mass_delete"] as? JsonObject) else null,
                answerResult = (status?.get("mass_delete_answer") as? JsonObject)?.get("result")?.jsonPrimitive?.contentOrNull,
            )
        }
    }
}

/** The engine, as the app sees it: text in, text out. The real one is the native library; tests use a fake. */
interface SyncEngine {
    /** False when the library is not in this build. */
    val available: Boolean
    fun runPass(configJson: String): String
    fun readStatus(dir: String): String
}

/** Runs one pass and says what happened. Pure: the clock, the network and the token are the caller's. */
class SyncRunner(private val engine: SyncEngine) {
    fun run(f: SyncFolder, url: String, token: String, adopt: Boolean): PassResult {
        if (!engine.available) return PassResult(SyncState.NO_ENGINE, false)
        return PassResult.parse(engine.runPass(SyncRules.passConfig(f, url, token, adopt)))
    }

    /**
     * One pass that carries the person's [answer] to a held set. The result is the pass's own return value (the status file is cleared by the
     * next pass). [retries] more tries when another pass is at work.
     */
    fun answer(f: SyncFolder, url: String, token: String, answer: MassAnswer, retries: Int = 3, pauseMs: Long = 2_000): PassResult {
        if (!engine.available) return PassResult(SyncState.NO_ENGINE, false)
        var r = PassResult.parse(engine.runPass(SyncRules.passConfig(f, url, token, false, answer = answer)))
        var n = 0
        while (r.errorCode == "busy" && n++ < retries) { Thread.sleep(pauseMs); r = PassResult.parse(engine.runPass(SyncRules.passConfig(f, url, token, false, answer = answer))) }
        return r
    }

    fun status(f: SyncFolder): PassResult {
        if (!engine.available) return PassResult(SyncState.NO_ENGINE, false)
        return PassResult.parse(engine.readStatus(f.stateDir.ifEmpty { f.dir }))
    }
}

/** Where the Download folder is: the public Download directory of the primary volume. */
object SyncPaths {
    fun downloads(primaryRoot: String): String = primaryRoot.trimEnd('/') + "/Download"

    /**
     * Whether [dir] holds a file of at least [threshold] bytes that changed after [sinceMs] (all levels, the engine's own folder left out).
     * The engine has no «skip large files» setting, so the app decides before a pass on a metered network: a large new file makes the
     * whole pass wait for Wi-Fi. Cautious on purpose: small files wait for that moment too, and nothing is lost.
     */
    fun hasLargeSince(dir: java.io.File, threshold: Long, sinceMs: Long): Boolean =
        dir.walkTopDown().onEnter { it.name != ".eri-sync" }.any { it.isFile && it.length() >= threshold && it.lastModified() > sinceMs }

    /** How many files, and how many bytes, a folder holds (all levels, hidden ones included): what the first pass would send. */
    fun summary(dir: java.io.File): Pair<Int, Long> {
        var n = 0
        var bytes = 0L
        dir.walkTopDown().onEnter { it.name != ".eri-sync" }.filter { it.isFile }.forEach { n++; bytes += it.length() }
        return n to bytes
    }
}
