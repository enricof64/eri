// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import io.github.enricof64.eri.files.FileOp
import io.github.enricof64.eri.files.FilesBackend
import io.github.enricof64.eri.files.FilesError
import io.github.enricof64.eri.files.FolderPage
import io.github.enricof64.eri.files.OpIds
import io.github.enricof64.eri.files.OpOutcome
import io.github.enricof64.eri.files.Space
import io.github.enricof64.eri.files.FilePath
import java.io.File
import java.nio.file.Files

/**
 * "Use my Downloads folder" and "Use my Desktop": one step that creates the right folder in the person's space and keeps the Mac's folder in
 * step with it (docs/dev/eri-files-shared-folders.md, E11 and sections 5 and 7).
 *
 * * **Downloads**: this device UPLOADS its downloads and keeps its own copies; it does not receive the other devices (they show in the apps as
 *   server-only entries). Upload only, into `<space>/Da sistemare/Downloads/<device label>`; **deleting a download here never deletes it on the server** (direction `upload-keep`).
 * * **Desktop** is not an inbox. By default a backup mirror, upload only, into `<space>/Mac/Desktop`: nothing comes back and nothing on the Mac is deleted because of the
 *   server (a file deleted on the Mac is deleted on the server too, into its trash). The person may choose two-way instead ([SyncDirection.TWO_WAY]): the same folder, in step both ways.
 */
enum class Preset(val key: String, val folder: String, private val base: List<String>, val direction: SyncDirection, private val perDevice: Boolean = false) {
    DOWNLOADS("downloads", "Downloads", listOf("Da sistemare", "Downloads"), SyncDirection.UPLOAD_KEEP, perDevice = true),
    DESKTOP("desktop", "Desktop", listOf("Mac", "Desktop"), SyncDirection.UPLOAD_ONLY);

    /** The server folder: Downloads gets one subfolder per device ([deviceLabel]) so the apps can show where a file came from. */
    fun remote(deviceLabel: String): List<String> = if (perDevice) base + Presets.cleanLabel(deviceLabel) else base
}

object Presets {
    /** Never synced (section 7): files a browser or an editor is still writing, and the system's own litter. The engine reads them as globs. */
    val DEFAULT_IGNORE = listOf(
        "*.crdownload", "*.part", "*.partial", "*.tmp", "*.temp", "*.download", "*.opdownload", "~\$*", ".~lock.*#",
        ".DS_Store", ".localized", "Thumbs.db", "desktop.ini", ".pending-*", ".trashed-*",
    )

    const val DEFAULT_DEVICE_LABEL = "Mac"

    /** A label is one folder name: no slash, no control characters, never empty. A setting, never a person name hard-coded. */
    fun cleanLabel(l: String): String = l.filter { it != '/' && it != '\\' && it.code >= 32 }.trim().take(60).ifEmpty { DEFAULT_DEVICE_LABEL }

    fun localDir(p: Preset, home: File) = File(home, p.folder)

    /** Does one of [DEFAULT_IGNORE] (a glob with `*` only) leave this name out? The engine decides for real; this is for the preview. */
    fun isIgnored(name: String): Boolean = DEFAULT_IGNORE.any { g -> Regex(g.split('*').joinToString(".*") { Regex.escape(it) }).matches(name) }

    /** How many top-level names the preview lists at most. */
    const val EXAMPLES = 5
}

/** Why a preset was not set up. The shell turns each into a sentence of its own (both languages). */
enum class PresetRefusal {
    ENGINE_TOO_OLD, NOT_ALLOWED_TO_READ, FOLDER_MISSING, MANAGED_BY_SYSTEM_CLOUD, NO_PERSONAL_SPACE, OVERLAPS_ANOTHER_FOLDER, SERVER,
}

/**
 * What the person is shown before saying yes. [existingFiles] counts the folder's own top-level entries (capped), [examples] names a few of
 * those that WILL be sent (never the ones the ignore rules leave out: partial downloads, `.DS_Store`...), [ignored] counts the ones that will
 * not, [refusal] is set when it cannot be done.
 */
data class PresetPreview(
    val preset: Preset, val dir: String, val space: String?, val remotePath: String, val existingFiles: Int, val refusal: PresetRefusal?, val detail: String? = null,
    val examples: List<String> = emptyList(), val ignored: Int = 0,
) {
    val ok get() = refusal == null
}

sealed interface PresetOutcome {
    data class Done(val folder: SyncFolder, val alreadySetUp: Boolean = false) : PresetOutcome
    data class Refused(val reason: PresetRefusal, val detail: String? = null) : PresetOutcome
}

/**
 * Is this folder kept by the system's own cloud option (Desktop and Documents in the cloud)? Two sync systems on one folder is how files are
 * lost, so such a folder is refused. **The detection is a heuristic and UNVERIFIED on a Mac** (docs/dev/eri-files-shared-folders.md section 5):
 * the folder resolves into the system's cloud container, or holds the system's placeholders (files that are not on this disk).
 */
fun interface CloudFolderDetector {
    fun managed(dir: File): Boolean

    companion object {
        const val PLACEHOLDER_SUFFIX = ".icloud"
        val SYSTEM = CloudFolderDetector { dir ->
            val real = runCatching { dir.canonicalPath }.getOrDefault(dir.path)
            "/Library/Mobile Documents/" in real || "/Library/CloudStorage/" in real ||
                dir.list()?.any { it.startsWith(".") && it.endsWith(PLACEHOLDER_SUFFIX) } == true
        }
    }
}

/** The folders of the server a preset needs: found by name, made when missing (a second run finds them). */
object RemoteFolders {
    /** The id of the folder at [segments] in [space], creating each missing one. */
    suspend fun ensure(backend: FilesBackend, space: String, segments: List<String>): String {
        var parent: String? = null
        var path = ""
        for (name in segments) {
            path = FilePath.child(path, name)
            parent = find(backend, space, parent, name) ?: run {
                when (val r = backend.apply(space, listOf(FileOp.Mkdir(OpIds.newId(), path))).single()) {
                    is OpOutcome.Done -> r.item.id
                    // made by another device a moment ago: it is there now
                    is OpOutcome.Failed -> if (r.error is FilesError.NameExists) find(backend, space, parent, name) ?: throw r.error else throw r.error
                }
            }
        }
        return parent ?: error("no folder name")
    }

    private suspend fun find(backend: FilesBackend, space: String, parent: String?, name: String): String? {
        var after: String? = null
        do {
            val page: FolderPage = backend.listFolder(space, parent, after)
            page.items.firstOrNull { it.isDir && it.name == name }?.let { return it.id }
            after = page.next
        } while (after != null)
        return null
    }
}

/** Which space is the person's own: the one they own; when none or several, null (the person is asked). */
fun personalSpace(spaces: List<Space>): Space? {
    val mine = spaces.filter { it.writable && !it.folderOnly }
    return mine.singleOrNull() ?: mine.filter { it.role == "owner" }.singleOrNull()
}

/**
 * The two presets, behind the seam of [FolderSync] (the engine) and [FilesBackend] (the server): tests pass fakes of both. Nothing here deletes
 * or moves a file; the local folder is only read (to count it and to see that it can be read).
 */
class QuickSetup(
    private val engine: FolderSync,
    private val backend: FilesBackend,
    private val home: File = File(System.getProperty("user.home")),
    private val cloud: CloudFolderDetector = CloudFolderDetector.SYSTEM,
    /** The name of the subfolder of this device under Downloads (a setting; the default is generic). */
    private val deviceLabel: String = Presets.DEFAULT_DEVICE_LABEL,
) {
    /** Looks at what a preset would do, changing nothing. [space] is the person's choice when [personalSpace] could not decide. */
    suspend fun preview(p: Preset, space: String? = null, direction: SyncDirection = p.direction): PresetPreview {
        val dir = Presets.localDir(p, home)
        val remote = p.remote(deviceLabel).joinToString(" / ")
        fun no(r: PresetRefusal, d: String? = null) = PresetPreview(p, dir.path, space, remote, 0, r, d)
        val need = SyncFolder(dir.path, "", "", folderPath = "x", direction = direction.wire, preset = p.key)
        if (engine.features.lacking(need).isNotEmpty()) return no(PresetRefusal.ENGINE_TOO_OLD, engine.features.lacking(need).joinToString())
        if (!dir.isDirectory) return no(PresetRefusal.FOLDER_MISSING)
        // the system asks the person once before an app may read Downloads or Desktop; a refusal shows up here as a read error
        val names = runCatching { Files.newDirectoryStream(dir.toPath()).use { s -> s.take(10_000).map { it.fileName.toString() } } }.getOrElse { return no(PresetRefusal.NOT_ALLOWED_TO_READ, it.message) }
        val count = names.size
        if (cloud.managed(dir)) return no(PresetRefusal.MANAGED_BY_SYSTEM_CLOUD)
        overlap(dir, p)?.let { return no(PresetRefusal.OVERLAPS_ANOTHER_FOLDER, it) }
        val chosen = space ?: runCatching { personalSpace(backend.spaces())?.name }.getOrElse { return no(PresetRefusal.SERVER, it.message) }
            ?: return no(PresetRefusal.NO_PERSONAL_SPACE)
        val (left, sent) = names.partition { Presets.isIgnored(it) }
        return PresetPreview(p, dir.path, chosen, remote, count, null, examples = sent.sorted().take(Presets.EXAMPLES), ignored = left.size)
    }

    /** Sets the preset up for real. Asking twice is harmless: a folder that is already set up is returned as it is. */
    suspend fun setUp(p: Preset, config: MacConfig, device: String, space: String? = null, adopt: Boolean = true, direction: SyncDirection = p.direction): PresetOutcome {
        val dir = Presets.localDir(p, home)
        engine.folders().firstOrNull { sameDir(it.dir, dir) && it.preset == p.key }?.let { return PresetOutcome.Done(it, alreadySetUp = true) }
        val pv = preview(p, space, direction)
        if (pv.refusal != null) return PresetOutcome.Refused(pv.refusal, pv.detail)
        val url = io.github.enricof64.eri.files.FilesEndpoint.resolve(config.serverUrl, config.filesUrl).orEmpty()
        if (TransportPolicy.refusesAny(config.serverUrl, config.filesUrl, url)) return PresetOutcome.Refused(PresetRefusal.SERVER, "plain http://")
        val rootId = try {
            RemoteFolders.ensure(backend, pv.space!!, p.remote(deviceLabel))
        } catch (e: Exception) {
            return PresetOutcome.Refused(PresetRefusal.SERVER, e.message)
        }
        val f = SyncFolder(dir.path, pv.space, url, root = rootId, folderPath = p.remote(deviceLabel).joinToString("/"), direction = direction.wire, preset = p.key)
        return engine.add(f, config.token, device, adopt, config.caFile).fold({ PresetOutcome.Done(f) }, { PresetOutcome.Refused(PresetRefusal.ENGINE_TOO_OLD, it.message) })
    }

    /** The spaces the person could choose from when [personalSpace] cannot tell. */
    suspend fun writableSpaces(): List<String> = runCatching { backend.spaces().filter { it.writable && !it.folderOnly }.map { it.name } }.getOrDefault(emptyList())

    private fun overlap(dir: File, p: Preset): String? {
        val mine = runCatching { dir.canonicalFile.toPath() }.getOrNull() ?: return null
        return engine.folders().firstOrNull { f ->
            val other = runCatching { File(f.dir).canonicalFile.toPath() }.getOrNull() ?: return@firstOrNull false
            if (other == mine) f.preset != p.key else (other.startsWith(mine) || mine.startsWith(other))
        }?.dir
    }

    private fun sameDir(a: String, b: File) = runCatching { File(a).canonicalFile == b.canonicalFile }.getOrDefault(false)
}
