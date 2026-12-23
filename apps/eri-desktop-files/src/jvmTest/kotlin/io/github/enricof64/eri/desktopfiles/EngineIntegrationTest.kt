// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import java.io.File
import java.net.ServerSocket
import java.nio.file.Files
import java.util.concurrent.TimeUnit
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/**
 * The whole Mac stack on a real disk: this app's [SyncEngine] drives the real `eri-sync` against the real `eri-files` server
 * (invented data, a loopback port). Needs both binaries (`cargo build -p eri-files-server -p eri-sync-fs`): set `ERI_SYNC_BIN` and
 * `ERI_FILES_BIN`; without them the test prints why and ends (this Gradle build is not in CI, a Mac runs it).
 */
class EngineIntegrationTest {
    private fun run(vararg cmd: String, env: Map<String, String> = emptyMap()): String {
        val pb = ProcessBuilder(*cmd).redirectErrorStream(true)
        pb.environment().putAll(env)
        val p = pb.start()
        val out = p.inputStream.bufferedReader().readText()
        check(p.waitFor() == 0) { "${cmd.toList()}: $out" }
        return out.trim()
    }

    private fun waitUntil(secs: Long, what: String, cond: () -> Boolean) {
        val end = System.nanoTime() + TimeUnit.SECONDS.toNanos(secs)
        while (System.nanoTime() < end) { if (cond()) return; Thread.sleep(250) }
        error("timed out: $what")
    }

    @Test
    fun aFolderAddedInTheShellReachesTheServerAndComesBackInASecondFolderAndCanBeAddedAgain() {
        val syncBin = System.getenv("ERI_SYNC_BIN")?.let(::File)
        val filesBin = System.getenv("ERI_FILES_BIN")?.let(::File)
        if (syncBin?.canExecute() != true || filesBin?.canExecute() != true) {
            println("EngineIntegrationTest: ERI_SYNC_BIN / ERI_FILES_BIN not set, nothing to run")
            return
        }
        val root = Files.createTempDirectory("eri-desktop-engine").toFile()
        val vol = File(root, "vol").apply { mkdirs() }
        val port = ServerSocket(0).use { it.localPort }
        val env = mapOf("ERI_FILES_VOLUMES" to "main=${vol.path}", "ERI_FILES_SCAN_INTERVAL" to "0")
        run(filesBin.path, "space-add", "--name", "docs", "--scope", "alice", env = env)
        val token = run(filesBin.path, "device-add", "--name", "mac-test", "--scope", "alice", env = env)
        val server = ProcessBuilder(filesBin.path, "serve").redirectErrorStream(true).redirectOutput(ProcessBuilder.Redirect.DISCARD)
            .also { it.environment().putAll(env + ("ERI_FILES_LISTEN" to "127.0.0.1:$port")) }.start()
        val dirs = AppDirs(File(root, "app"))
        val engine = SyncEngine(SyncRegistry(dirs.ensure().folders)) { syncBin }
        try {
            waitUntil(20, "the server") { runCatching { java.net.Socket("127.0.0.1", port).close() }.isSuccess }
            val folder = File(root, "My Files").apply { mkdirs() }
            File(folder, "hello.txt").apply { writeText("from the Mac"); setLastModified(System.currentTimeMillis() - 60_000) }
            val f = SyncFolder(folder.path, "docs", "http://127.0.0.1:$port")
            engine.add(f, token, "mac-test", adopt = true).getOrThrow()
            assertTrue(engine.isRunning(folder.path))
            val onServer = File(vol, "spaces/docs/hello.txt")
            waitUntil(60, "the file on the server") { onServer.isFile && onServer.readText() == "from the Mac" }
            waitUntil(30, "state idle") { engine.status(folder.path).state == "idle" }
            // a second folder of the same space gets the file back through the server (the download direction)
            val second = File(root, "Second Copy").apply { mkdirs() }
            engine.add(SyncFolder(second.path, "docs", f.url), token, "mac-test-2", adopt = false).getOrThrow()
            waitUntil(60, "the file in the second folder") { File(second, "hello.txt").let { it.isFile && it.readText() == "from the Mac" } }
            // removing a folder stops its engine and leaves its files alone; adding it again later just works
            assertEquals(setOf(folder.path, second.path), engine.registry.load().map { it.dir }.toSet())
            engine.remove(folder.path)
            assertTrue(!engine.isRunning(folder.path))
            assertEquals("from the Mac", File(folder, "hello.txt").readText())
            val before = engine.status(folder.path).updated
            engine.add(f, token, "mac-test", adopt = false).getOrThrow()
            waitUntil(30, "a new pass ends in step") { engine.status(folder.path).let { it.updated > before && it.state == "idle" } }
            assertTrue(engine.isRunning(folder.path))
        } finally {
            engine.stopAll()
            server.destroy()
            server.waitFor(5, TimeUnit.SECONDS)
            root.deleteRecursively()
        }
    }
}
