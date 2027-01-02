// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import java.io.File
import java.util.concurrent.TimeUnit
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive

private val json = Json { ignoreUnknownKeys = true; prettyPrint = true; encodeDefaults = true }

/** A folder of this Mac kept in step with a space. The engine's own state lives inside it (`.eri-sync/`). */
@Serializable
data class SyncFolder(
    val dir: String,
    val space: String,
    val url: String,
    /** The id of the server folder that is the root of this sync (a folder inside [space], not the whole space); null = the space itself. */
    val root: String? = null,
    /** The path of that server folder inside [space] (`Da sistemare/Downloads/Mac`): what the engine is given (`--folder`); [root] is the id found when it was made. */
    val folderPath: String? = null,
    /** `two-way`, `upload-only` (mirror: nothing comes back, nothing is deleted here), `upload-keep` (like upload-only, but a local deletion never reaches the server) or `download-only`. */
    val direction: String = SyncDirection.TWO_WAY.wire,
    /** The preset that set the folder up (`downloads`, `desktop`), or null for a folder the person chose. */
    val preset: String? = null,
)

enum class SyncDirection(val wire: String) { TWO_WAY("two-way"), UPLOAD_ONLY("upload-only"), UPLOAD_KEEP("upload-keep"), DOWNLOAD_ONLY("download-only") }

/**
 * What a build of `eri-sync` can do beyond keeping a whole space in step (docs/dev/eri-files-shared-folders.md, section 8: E1 folder as root,
 * E2 state outside the folder, E3 ignore rules, E6 direction). An engine that cannot do what a folder asks for is NEVER given the folder:
 * an old engine that ignored `--direction upload-only` would sync the Desktop both ways.
 */
data class EngineFeatures(val folderRoot: Boolean = false, val stateDir: Boolean = false, val ignoreRules: Boolean = false, val direction: Boolean = false, val uploadKeep: Boolean = false) {
    fun lacking(f: SyncFolder): List<String> = buildList {
        if ((f.root != null || f.folderPath != null) && !folderRoot) add("folder as root")
        if (f.direction != SyncDirection.TWO_WAY.wire && !direction) add("sync direction")
        if (f.direction == SyncDirection.UPLOAD_KEEP.wire && !uploadKeep) add("upload without deleting")
        if (f.preset != null && !ignoreRules) add("ignore rules")
    }

    companion object {
        val NONE = EngineFeatures()
        val ALL = EngineFeatures(true, true, true, true, true)
        /** The answer of `eri-sync capabilities` (PROVISIONAL name: it is read as `{"folder_root":true,...}`; anything else means NONE). */
        fun parse(text: String): EngineFeatures = runCatching {
            val o = json.parseToJsonElement(text).jsonObject
            fun b(k: String) = o[k]?.jsonPrimitive?.contentOrNull == "true"
            EngineFeatures(b("folder_root"), b("state_dir"), b("ignore_rules"), b("direction"), b("upload_keep"))
        }.getOrDefault(NONE)
    }
}

/** What the presets and the folder screens need of the sync engine; [SyncEngine] is the real one, a test passes a fake. */
interface FolderSync {
    val features: EngineFeatures
    fun folders(): List<SyncFolder>
    fun add(f: SyncFolder, token: String, device: String, adopt: Boolean, caFile: String? = null): Result<Unit>
}

/** `.eri-sync/status.json` of the engine (docs/dev/eri-files-sync.md, "The Mac client contract"). Unknown fields are ignored. */
@Serializable
data class SyncStatus(
    val version: Int = 0,
    val state: String = "never",
    val updated: Long = 0,
    @SerialName("last_in_step") val lastInStep: Long? = null,
    val space: String = "",
    val device: String = "",
    val rounds: Int = 0,
    val quarantined: List<StatusPath> = emptyList(),
    val blocked: List<StatusPath> = emptyList(),
    @SerialName("pending_ops") val pendingOps: Int = 0,
    val parked: Int = 0,
    val message: String? = null,
    val reason: String? = null,
    /** The set of deletions held for a person (state `needs_confirmation`, reason `mass_delete_held`). */
    @SerialName("mass_delete") val massDelete: MassDelete? = null,
    @SerialName("mass_delete_answer") val massDeleteAnswer: MassDeleteAnswerStatus? = null,
) {
    /** Did the engine write this status recently? A watcher left by an earlier run of the app still counts as running. */
    fun fresh(nowSecs: Long, withinSecs: Long = 90) = updated > 0 && nowSecs - updated <= withinSecs

    /** Is a person's decision or attention needed (not just waiting)? */
    val needsAttention get() = state in ATTENTION || quarantined.isNotEmpty() || blocked.isNotEmpty()

    companion object {
        val ATTENTION = setOf("revoked", "root_missing", "needs_confirmation", "disk_full")
        fun parse(text: String): SyncStatus = runCatching { json.decodeFromString<SyncStatus>(text) }.getOrDefault(SyncStatus())
    }
}

@Serializable
data class StatusPath(val path: String = "", val why: String = "")

/**
 * Writes [text] to [file] so that a crash in the middle leaves the old content or the new one, never half: a temporary file in the
 * same folder (so the rename stays on one volume), flushed to disk, then moved over the target in one step.
 */
fun writeAtomically(file: File, text: String) {
    val dir = file.absoluteFile.parentFile?.also { it.mkdirs() }
    val tmp = File.createTempFile(file.name + ".", ".tmp", dir)
    try {
        java.io.FileOutputStream(tmp).use { o -> o.write(text.toByteArray()); o.fd.sync() }
        java.nio.file.Files.move(tmp.toPath(), file.toPath(), java.nio.file.StandardCopyOption.ATOMIC_MOVE, java.nio.file.StandardCopyOption.REPLACE_EXISTING)
    } finally {
        tmp.delete()
    }
}

/** Exit code of `eri-sync watch` when another watch already holds the folder (one watch per folder, enforced by the engine). */
const val WATCH_ALREADY_RUNNING = 6

/** The list of synced folders, kept in `folders.json` (the folders themselves hold the truth; this is only the list). */
class SyncRegistry(val file: File) {
    fun load(): List<SyncFolder> = runCatching { json.decodeFromString<List<SyncFolder>>(file.readText()) }.getOrDefault(emptyList())

    fun add(f: SyncFolder) = save(load().filterNot { it.dir == f.dir } + f)

    fun remove(dir: String) = save(load().filterNot { it.dir == dir })

    private fun save(l: List<SyncFolder>) {
        file.absoluteFile.parentFile?.mkdirs()
        writeAtomically(file, json.encodeToString(l))
    }
}

/** The command lines of `eri-sync` (pure: a test checks them without running anything). The token never appears in one. */
object SyncCommands {
    /** [tokenFile] is read once; with [keychainAccount] instead, the token is not in a file at all: the engine reads that Keychain item. */
    fun init(dir: String, url: String, space: String, tokenFile: String?, device: String, adopt: Boolean, caFile: String? = null, keychainAccount: String? = null, folder: SyncFolder? = null): List<String> =
        buildList {
            addAll(listOf("init", "--dir", dir, "--url", url, "--space", space))
            if (keychainAccount != null) addAll(listOf("--token-keychain-account", keychainAccount, "--token-keychain-service", KeychainSecretStore.SERVICE))
            else addAll(listOf("--token-file", requireNotNull(tokenFile) { "a token file or a Keychain account" }))
            addAll(listOf("--device", device))
            if (adopt) add("--adopt")
            if (!caFile.isNullOrBlank()) addAll(listOf("--ca-file", caFile))
            // a folder of a space (the engine finds its id itself), the direction, and the ignore rules as ONE comma-separated list (the engine
            // reads the first `--ignore` only); a folder that needs them of an engine that lacks them is refused by EngineFeatures first
            folder?.folderPath?.let { addAll(listOf("--folder", it)) }
            if (folder != null && folder.direction != SyncDirection.TWO_WAY.wire) addAll(listOf("--direction", folder.direction))
            if (folder?.preset != null) addAll(listOf("--ignore", Presets.DEFAULT_IGNORE.joinToString(",")))
        }

    fun watch(dir: String, intervalSecs: Int = 20): List<String> = listOf("watch", "--dir", dir, "--interval", intervalSecs.toString())

    /** One pass; with an [answer] it is the answer to ONE held set (`--confirm-mass-delete=<digest>` or `--restore-mass-delete=<digest>`). Never a bare flag. */
    fun once(dir: String, answer: MassAnswer? = null): List<String> =
        buildList { addAll(listOf("once", "--dir", dir)); if (answer != null) add(answer.flag) }

    fun status(dir: String): List<String> = listOf("status", "--dir", dir, "--json")

    fun release(dir: String, path: String): List<String> = listOf("release", "--dir", dir, path)
}

/**
 * Starts and stops `eri-sync` for the registered folders. One `watch` child per folder, held by its own process handle (never
 * found by name), ended when the app quits or the folder is removed. A child that died is started again by [ensureRunning].
 */
class SyncEngine(val registry: SyncRegistry, private val binary: () -> File?) : FolderSync {
    /** The login items of the folders (a Mac with launchd); null elsewhere and in a scratch home. Set once, before the first [start]. */
    var launchAgents: LaunchAgents? = null
    private val agents get() = launchAgents

    /** Where the device tokens of the folders are kept instead of their `.eri-sync/config.json` (the Keychain). Set once, before the first [start]. */
    var secrets: SecretStore = NoSecretStore

    private val running = HashMap<String, Process>()

    /** A `watch` left by an earlier run of the app (it was killed, or crashed) that is taken over instead of started again. */
    private val adopted = HashMap<String, ProcessHandle>()

    /** Folders whose watch was refused by the engine because somebody else holds the folder: not asked again before the time (ms) given. */
    private val refusedUntil = HashMap<String, Long>()

    /** Once the app is closing no watch is started any more (a loop that restarts one in the middle of the quit leaves an orphan). */
    @Volatile private var closing = false

    /** Where the PID of each watch is kept (beside the folder list): what lets the next run of the app find a watcher that outlived it. */
    private val pidDir get() = File(registry.file.absoluteFile.parentFile, "watch-pids")
    private fun pidFile(dir: String) = File(pidDir, accountFor(dir) + ".pid")

    /** What this build of the engine can do: asked once (`eri-sync capabilities`); an engine that does not know the word has none of it. */
    override val features: EngineFeatures by lazy {
        val bin = binary() ?: return@lazy EngineFeatures.NONE
        runCatching {
            val p = ProcessBuilder(listOf(bin.path, "capabilities")).redirectErrorStream(false).start()
            p.outputStream.close()
            val out = p.inputStream.bufferedReader().readText()
            p.errorStream.readAllBytes()
            if (p.waitFor(10, TimeUnit.SECONDS) && p.exitValue() == 0) EngineFeatures.parse(out) else EngineFeatures.NONE
        }.getOrDefault(EngineFeatures.NONE)
    }

    override fun folders(): List<SyncFolder> = registry.load()

    val available: Boolean get() = binary()?.canExecute() == true

    @Synchronized
    fun isRunning(dir: String) = running[dir]?.isAlive == true || adopted[dir]?.isAlive == true

    @Synchronized
    fun start(dir: String): Boolean {
        if (closing) return false
        if (isRunning(dir)) return true
        // a LaunchAgent keeps this folder: a second watcher would only be refused by the engine's lock, and started again every 15 seconds
        if (agents?.isInstalled(dir) == true) return true
        val bin = binary() ?: return false
        // a watcher of an earlier run that is still alive: taken over (the same engine) or ended (an older copy of it), never doubled
        if (adoptOrphan(dir, bin)) return true
        // the engine refused the last one: somebody else (a watch started by hand) holds the folder; do not ask again at once
        running[dir]?.takeIf { !it.isAlive && it.exitValue() == WATCH_ALREADY_RUNNING }?.let {
            refusedUntil[dir] = System.currentTimeMillis() + REFUSED_PAUSE_MS
            running.remove(dir)
        }
        if ((refusedUntil[dir] ?: 0L) > System.currentTimeMillis()) return true
        val p = ProcessBuilder(listOf(bin.path) + SyncCommands.watch(dir)).redirectErrorStream(true)
            .redirectOutput(ProcessBuilder.Redirect.DISCARD).start()
        running[dir] = p
        recordPid(dir, p.toHandle())
        return true
    }

    private fun recordPid(dir: String, h: ProcessHandle) {
        runCatching {
            val started = h.info().startInstant().orElse(null)?.toEpochMilli() ?: return
            writeAtomically(pidFile(dir), "${h.pid()}\n$started\n")
        }
    }

    /**
     * The PID file of [dir] names a process that is alive, is the same one (its start time matches: a PID that the system gave to
     * something else is not it) and runs THIS engine: it is kept as the folder's watcher. Running an older copy of the engine, it is
     * ended, so that the folder gets one of the current one. True = there is a watcher for the folder now.
     */
    private fun adoptOrphan(dir: String, bin: File): Boolean {
        val f = pidFile(dir).takeIf { it.isFile } ?: return false
        val lines = runCatching { f.readLines() }.getOrDefault(emptyList())
        val pid = lines.getOrNull(0)?.trim()?.toLongOrNull()
        val started = lines.getOrNull(1)?.trim()?.toLongOrNull()
        val h = if (pid != null && started != null) ProcessHandle.of(pid).orElse(null) else null
        val same = h != null && h.isAlive && h.info().startInstant().map { kotlin.math.abs(it.toEpochMilli() - started!!) <= 2000 }.orElse(false)
        if (!same || h == null) { f.delete(); return false }
        // this engine = the binary is the process itself, or (a script stand-in, an interpreter) is named in its arguments
        val cmd = h.info().command().orElse(null)
        fun isBin(p: String) = runCatching { File(p).canonicalPath == bin.canonicalPath }.getOrDefault(false)
        if (cmd != null && !isBin(cmd) && h.info().arguments().orElse(emptyArray<String>()).none(::isBin)) {
            terminate(h)
            f.delete()
            return false
        }
        adopted[dir] = h
        return true
    }

    private fun terminate(h: ProcessHandle) {
        h.destroy()
        val gone = runCatching { h.onExit().get(5, TimeUnit.SECONDS) }.isSuccess
        if (!gone && h.isAlive) { h.destroyForcibly(); runCatching { h.onExit().get(5, TimeUnit.SECONDS) } }
    }

    @Synchronized
    fun stop(dir: String) {
        running.remove(dir)?.let { p ->
            p.destroy()
            if (!p.waitFor(5, TimeUnit.SECONDS)) { p.destroyForcibly(); p.waitFor(5, TimeUnit.SECONDS) }
        }
        adopted.remove(dir)?.let(::terminate)
        refusedUntil.remove(dir)
        pidFile(dir).delete()
    }

    fun stopAll() = synchronized(this) { (running.keys + adopted.keys).toList() }.forEach(::stop)

    /** The app is quitting: every watcher it holds (its own children and the ones it took over) ends, and none is started again. */
    fun shutdown() {
        closing = true
        stopAll()
    }

    /** Starts what should run: every registered folder. Call when the app opens and now and then. */
    fun ensureRunning() {
        refreshAgentEngine()
        registry.load().forEach { moveTokenToSecrets(it.dir); start(it.dir) }
    }

    /**
     * The login items run a COPY of the engine: after an app update it is the old one until it is replaced, so a fix in the engine would
     * never reach a folder kept in step when the app is closed. Replaced only when the bytes differ, and then those agents are loaded again.
     */
    internal fun refreshAgentEngine() {
        val a = agents ?: return
        val installed = registry.load().map { it.dir }.filter(a::isInstalled)
        if (installed.isEmpty()) return
        val bin = binary() ?: return
        if (a.refreshEngine(bin)) installed.forEach { a.install(it, bin) }
    }

    /** Sets a folder up (the token goes to the Keychain, or through a private temporary file, never the command line) and starts watching it. */
    override fun add(f: SyncFolder, token: String, device: String, adopt: Boolean, caFile: String?): Result<Unit> = runCatching {
        val bin = binary() ?: error("eri-sync was not found")
        check(!TransportPolicy.refusesPlainHttp(f.url)) { "a plain http:// address is only allowed for this machine: use https://" }
        // an ordinary folder (a whole space, two-way) needs nothing new of the engine, which is then not even asked
        if (f.root != null || f.folderPath != null || f.preset != null || f.direction != SyncDirection.TWO_WAY.wire) {
            features.lacking(f).takeIf { it.isNotEmpty() }?.let { error("this eri-sync cannot do yet: ${it.joinToString()}") }
        }
        // a folder that was kept in step before (and removed from the list) is already set up: take the new token and go on
        if (!refreshConfig(File(f.dir), f.url, f.space, token)) {
            val account = accountFor(f.dir)
            val inSecrets = secrets.put(account, token)
            val tokenFile = if (inSecrets) null else File.createTempFile("eri-sync-token", null)
            try {
                tokenFile?.let { writePrivate(it, token) }
                val p = ProcessBuilder(listOf(bin.path) + SyncCommands.init(f.dir, f.url, f.space, tokenFile?.path, device, adopt, caFile, if (inSecrets) account else null, f))
                    .redirectErrorStream(true).start()
                val out = p.inputStream.bufferedReader().readText()
                if (p.waitFor() != 0) { if (inSecrets) secrets.delete(account); error(out.trim().ifEmpty { "eri-sync init failed" }) }
            } finally {
                tokenFile?.delete()
            }
        }
        registry.add(f)
        start(f.dir)
    }

    /** The Keychain account of a folder's token: stable for the path, never the path itself. */
    fun accountFor(dir: String) = "sync-" + java.security.MessageDigest.getInstance("SHA-256").digest(dir.toByteArray()).joinToString("") { "%02x".format(it) }.take(16)

    /** True when [dir] already holds the setup of this very space and address (its token is replaced); false = set it up. */
    private fun refreshConfig(dir: File, url: String, space: String, token: String): Boolean {
        val cfg = File(dir, ".eri-sync/config.json").takeIf { it.isFile } ?: return false
        val o = runCatching { json.parseToJsonElement(cfg.readText()).jsonObject }.getOrNull() ?: return false
        if (o["url"]?.jsonPrimitive?.contentOrNull != url || o["space"]?.jsonPrimitive?.contentOrNull != space) {
            error("${dir.path} is already kept in step with another space or address: remove .eri-sync there first")
        }
        val account = accountFor(dir.path)
        writePrivate(cfg, json.encodeToString(JsonObject.serializer(), withToken(o, token, account) ?: o))
        return true
    }

    /** [o] with the token in the Keychain (the file keeps only where to find it) when it can be, in the file when not. Null: nothing to change. */
    private fun withToken(o: JsonObject, token: String, account: String): JsonObject? =
        if (secrets.put(account, token)) {
            JsonObject(o + ("token" to JsonPrimitive("")) + ("token_keychain" to JsonObject(mapOf("service" to JsonPrimitive(KeychainSecretStore.SERVICE), "account" to JsonPrimitive(account)))))
        } else {
            JsonObject((o - "token_keychain") + ("token" to JsonPrimitive(token)))
        }

    /**
     * A folder set up by an earlier version holds its token in `.eri-sync/config.json`: move it to the Keychain. A login item runs a COPY of the
     * engine, so it is replaced first by one that can read the Keychain. No Keychain, or a folder already moved: nothing happens.
     */
    fun moveTokenToSecrets(dir: String) {
        if (secrets === NoSecretStore) return
        val cfg = File(dir, ".eri-sync/config.json").takeIf { it.isFile } ?: return
        val o = runCatching { json.parseToJsonElement(cfg.readText()).jsonObject }.getOrNull() ?: return
        val token = o["token"]?.jsonPrimitive?.contentOrNull.orEmpty()
        if (token.isEmpty()) return
        // 1. the Keychain must take it (else the token stays where it is and nothing else is touched: no agent restart every 15 seconds)
        val moved = withToken(o, token, accountFor(dir)) ?: return
        if (!moved["token"]?.jsonPrimitive?.contentOrNull.isNullOrEmpty()) return
        // 2. a login item runs a COPY of the engine: it gets one that reads the Keychain before the file stops holding the token
        if (agents?.isInstalled(dir) == true) {
            val bin = binary() ?: return
            if (agents?.install(dir, bin)?.isSuccess != true) return
        }
        // 3. the file
        writePrivate(cfg, json.encodeToString(JsonObject.serializer(), moved))
    }

    fun remove(dir: String) {
        stop(dir)
        agents?.remove(dir)
        secrets.delete(accountFor(dir))
        registry.remove(dir) // the folder and its files stay exactly as they are
    }

    /** Lets a quarantined file be uploaded (the next pass sends it). */
    fun release(dir: String, path: String): Boolean {
        val bin = binary() ?: return false
        val p = ProcessBuilder(listOf(bin.path) + SyncCommands.release(dir, path)).redirectErrorStream(true).redirectOutput(ProcessBuilder.Redirect.DISCARD).start()
        return p.waitFor() == 0
    }

    /**
     * Answers a held set of deletions: one `eri-sync once` with the digest. Runs next to a watch (one pass at a time: a pass in progress
     * is BUSY and is asked again a few times). The result comes from this command's own exit code, not from a status read later.
     */
    fun answerMassDelete(dir: String, answer: MassAnswer, retries: Int = 3, pauseMs: Long = 2_000): MassOutcome {
        val bin = binary() ?: return MassOutcome.FAILED
        repeat(retries + 1) { i ->
            val p = ProcessBuilder(listOf(bin.path) + SyncCommands.once(dir, answer)).redirectErrorStream(true).start()
            p.outputStream.close()
            val out = p.inputStream.bufferedReader().readText().take(2_000)
            val o = MassOutcome.fromExit(p.waitFor(), out)
            if (o != MassOutcome.BUSY || i == retries) return o
            Thread.sleep(pauseMs)
        }
        return MassOutcome.BUSY
    }

    /** Turns "keep this folder in step when the app is closed" on or off. On: the app's own watcher hands over to the agent. */
    fun setAgent(dir: String, on: Boolean): Result<Unit> {
        val a = agents ?: return Result.failure(IllegalStateException("not available here"))
        if (!on) { a.remove(dir); start(dir); return Result.success(Unit) }
        val bin = binary() ?: return Result.failure(IllegalStateException("eri-sync was not found"))
        stop(dir)
        return a.install(dir, bin).onFailure { start(dir) }
    }

    fun status(dir: String): SyncStatus =
        File(dir, ".eri-sync/status.json").takeIf { it.isFile }?.let { SyncStatus.parse(it.readText()) } ?: SyncStatus()

    companion object {
        private const val REFUSED_PAUSE_MS = 5 * 60 * 1000L

        /** `ERI_SYNC_BIN`, then next to the app (`Contents/app/eri-sync`), then the usual places. */
        fun find(): File? {
            val candidates = buildList {
                System.getenv("ERI_SYNC_BIN")?.let { add(File(it)) }
                System.getProperty("compose.application.resources.dir")?.let { add(File(it, "eri-sync")) }
                add(File(System.getProperty("user.home"), ".local/bin/eri-sync"))
                add(File("/usr/local/bin/eri-sync"))
            }
            return candidates.firstOrNull { it.canExecute() }
        }
    }
}
