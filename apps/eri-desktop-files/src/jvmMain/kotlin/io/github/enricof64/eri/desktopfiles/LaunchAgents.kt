// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import java.io.File
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import java.security.MessageDigest
import java.util.concurrent.TimeUnit

/**
 * "Keep this folder in step when the app is closed": one LaunchAgent per folder runs `eri-sync watch` at login and again if it dies.
 * It is the person's own agent (`~/Library/LaunchAgents`, loaded in their GUI session), never a daemon of the system. The agent runs a
 * COPY of the engine kept in the app's own folder (`bin/eri-sync`), so it keeps working if the app is moved or replaced, and it
 * knows the folder only by its path: the token is in the folder's `.eri-sync/config.json`, as for a watcher the app starts itself.
 * [launchctl] is injected so a test does not touch the real launchd.
 */
class LaunchAgents(
    private val agentsDir: File = File(System.getProperty("user.home"), "Library/LaunchAgents"),
    private val appDir: File,
    private val logsDir: File = File(System.getProperty("user.home"), "Library/Logs/ERI Files"),
    private val launchctl: (List<String>) -> Boolean = ::runLaunchctl,
    private val uid: () -> String = { currentUid() },
) {
    fun label(dir: String) = "$PREFIX.${sha(dir).take(12)}"
    fun plistFile(dir: String) = File(agentsDir, label(dir) + ".plist")
    fun isInstalled(dir: String) = plistFile(dir).isFile

    /** Writes the agent and loads it. A folder that is already kept by an agent is replaced (the engine copy is refreshed). */
    fun install(dir: String, engine: File, intervalSecs: Int = 20): Result<Unit> = runCatching {
        require(engine.canExecute()) { "eri-sync was not found" }
        val bin = File(appDir, "bin/eri-sync")
        copyEngine(engine)
        agentsDir.mkdirs(); logsDir.mkdirs()
        val plist = plistFile(dir)
        if (plist.isFile) launchctl(listOf("bootout", "gui/${uid()}/${label(dir)}"))
        plist.writeText(plist(label(dir), bin.path, dir, intervalSecs, File(logsDir, label(dir) + ".log").path))
        check(launchctl(listOf("bootstrap", "gui/${uid()}", plist.path))) { "launchctl could not load the agent" }
    }

    /**
     * Brings the agents' copy of the engine up to date with [engine] (the one the app ships). True when the copy changed: agents that are
     * already running still hold the old one and must be loaded again ([install] does that). Nothing happens when the bytes are the same.
     */
    fun refreshEngine(engine: File): Boolean = engine.canExecute() && copyEngine(engine)

    private fun copyEngine(engine: File): Boolean {
        val bin = File(appDir, "bin/eri-sync")
        bin.parentFile.mkdirs()
        if (sameFile(engine, bin)) return false
        val tmp = File(bin.parentFile, "eri-sync.tmp")
        Files.copy(engine.toPath(), tmp.toPath(), StandardCopyOption.REPLACE_EXISTING)
        tmp.setExecutable(true, true)
        Files.move(tmp.toPath(), bin.toPath(), StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE)
        return true
    }

    /** Unloads and deletes it. The folder, its files and its engine state are not touched. */
    fun remove(dir: String) {
        if (!isInstalled(dir)) return
        launchctl(listOf("bootout", "gui/${uid()}/${label(dir)}"))
        plistFile(dir).delete()
    }

    companion object {
        const val PREFIX = "io.github.enricof64.eri-sync"

        private fun sha(s: String) = MessageDigest.getInstance("SHA-256").digest(s.toByteArray()).joinToString("") { "%02x".format(it) }

        private fun sameFile(a: File, b: File) = b.isFile && a.length() == b.length() && a.readBytes().contentEquals(b.readBytes())

        /** The property list of the agent. Pure: a test reads it back. */
        fun plist(label: String, binary: String, dir: String, intervalSecs: Int, log: String): String = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>${xml(label)}</string>
  <key>ProgramArguments</key>
  <array>
    <string>${xml(binary)}</string>
    <string>watch</string>
    <string>--dir</string>
    <string>${xml(dir)}</string>
    <string>--interval</string>
    <string>$intervalSecs</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ProcessType</key><string>Background</string>
  <key>StandardOutPath</key><string>${xml(log)}</string>
  <key>StandardErrorPath</key><string>${xml(log)}</string>
</dict>
</plist>
"""

        private fun xml(s: String) = s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\"", "&quot;")

        private fun currentUid(): String = runCatching {
            val p = ProcessBuilder("/usr/bin/id", "-u").start()
            p.inputStream.bufferedReader().readText().trim().also { p.waitFor(5, TimeUnit.SECONDS) }
        }.getOrDefault("501")

        private fun runLaunchctl(args: List<String>): Boolean = runCatching {
            val p = ProcessBuilder(listOf("/bin/launchctl") + args).redirectErrorStream(true).redirectOutput(ProcessBuilder.Redirect.DISCARD).start()
            p.waitFor(20, TimeUnit.SECONDS) && p.exitValue() == 0
        }.getOrDefault(false)
    }
}
