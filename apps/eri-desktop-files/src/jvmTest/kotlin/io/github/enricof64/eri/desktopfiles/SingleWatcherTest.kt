// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import java.io.File
import java.nio.file.Files
import java.util.concurrent.TimeUnit
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** One `eri-sync watch` per folder: the app keeps the PID of its child, takes over or ends one left by an earlier run, and never doubles it. Invented data. */
class SingleWatcherTest {
    private fun tmp(): File = Files.createTempDirectory("eri-desktop-files-watch").toFile()

    /** An engine stand-in: every start is logged to `starts.txt`, then it stays alive like a watch. */
    private fun watcher(d: File, name: String = "eri-sync") =
        File(d, name).apply { writeText("#!/bin/sh\necho started >> '${File(d, "starts.txt").path}'\nsleep 60\n"); setExecutable(true) }

    private fun starts(d: File) = File(d, "starts.txt").takeIf { it.isFile }?.readLines()?.size ?: 0

    private fun waitFor(ms: Long = 5000, cond: () -> Boolean): Boolean {
        val end = System.currentTimeMillis() + ms
        while (System.currentTimeMillis() < end) { if (cond()) return true; Thread.sleep(50) }
        return cond()
    }

    private fun engine(d: File, bin: File) = SyncEngine(SyncRegistry(File(d, "folders.json"))) { bin }

    @Test
    fun aWatcherLeftByAKilledAppIsTakenOverNotDoubled() {
        val d = tmp()
        val bin = watcher(d)
        val folder = File(d, "f").apply { mkdirs() }.path
        val first = engine(d, bin)
        assertTrue(first.start(folder))
        assertTrue(waitFor { starts(d) == 1 })
        val pid = File(d, "watch-pids").listFiles()!!.single().readLines()[0].toLong()
        // the app is killed with kill -9: nothing ran stop(); the child lives on, and a new run of the app opens
        val second = engine(d, bin)
        assertTrue(second.start(folder))
        assertFalse(waitFor(600) { starts(d) > 1 }, "no second watcher is started")
        assertTrue(second.isRunning(folder))
        assertTrue(ProcessHandle.of(pid).get().isAlive)
        // closing the app normally ends the one it took over
        second.shutdown()
        assertTrue(waitFor { ProcessHandle.of(pid).map { !it.isAlive }.orElse(true) }, "the watcher ends with the app")
        assertFalse(second.isRunning(folder))
        assertTrue(File(d, "watch-pids").listFiles()!!.isEmpty())
        // after the shutdown nothing is started again (a loop that calls ensureRunning late would leave an orphan)
        assertFalse(second.start(folder))
        assertEquals(1, starts(d))
        d.deleteRecursively()
    }

    @Test
    fun aWatcherOfAnOlderCopyOfTheEngineIsEndedAndReplaced() {
        val d = tmp()
        val old = watcher(d, "old-sync")
        val folder = File(d, "f").apply { mkdirs() }.path
        val first = engine(d, old)
        first.start(folder)
        assertTrue(waitFor { starts(d) == 1 }, "the first watcher is really up before the next run looks at it")
        val pid = File(d, "watch-pids").listFiles()!!.single().readLines()[0].toLong()
        val current = watcher(d, "eri-sync")
        val second = engine(d, current)
        assertTrue(second.start(folder))
        assertTrue(waitFor { ProcessHandle.of(pid).map { !it.isAlive }.orElse(true) }, "the old watcher is ended")
        assertTrue(waitFor { starts(d) == 2 }, "and the folder gets one of the current engine")
        second.shutdown()
        d.deleteRecursively()
    }

    @Test
    fun aPidThatBelongsToSomethingElseIsNotTouched() {
        val d = tmp()
        val bin = watcher(d)
        val folder = File(d, "f").apply { mkdirs() }.path
        val other = ProcessBuilder("sleep", "60").start() // not ours: the PID file names it with a start time that is not its own
        try {
            val e = engine(d, bin)
            File(d, "watch-pids").mkdirs()
            File(d, "watch-pids/${e.accountFor(folder)}.pid").writeText("${other.pid()}\n1000\n")
            assertTrue(e.start(folder))
            assertTrue(waitFor { starts(d) == 1 }, "a new watcher is started")
            assertTrue(other.isAlive, "the stranger is left alone")
            e.shutdown()
        } finally {
            other.destroyForcibly(); other.waitFor(5, TimeUnit.SECONDS)
        }
        d.deleteRecursively()
    }

    @Test
    fun aWatcherTheEngineRefusedIsNotStartedAgainAtOnce() {
        val d = tmp()
        val bin = File(d, "eri-sync").apply { writeText("#!/bin/sh\necho started >> '${File(d, "starts.txt").path}'\nexit 6\n"); setExecutable(true) }
        val folder = File(d, "f").apply { mkdirs() }.path
        val e = engine(d, bin)
        assertTrue(e.start(folder))
        assertTrue(waitFor { starts(d) == 1 })
        assertTrue(waitFor { !e.isRunning(folder) })
        e.start(folder) // sees that it was refused (6) and backs off
        e.start(folder)
        e.start(folder)
        assertFalse(waitFor(600) { starts(d) > 1 }, "somebody else holds the folder: the app does not ask every 15 seconds")
        e.shutdown()
        d.deleteRecursively()
    }

    @Test
    fun theFolderListIsWrittenInOneStepAndLeavesNothingBehind() {
        val d = tmp()
        val file = File(d, "folders.json")
        val reg = SyncRegistry(file)
        reg.add(SyncFolder("/tmp/nova", "docs", "https://files.example.org"))
        reg.add(SyncFolder("/tmp/luna", "docs", "https://files.example.org"))
        assertEquals(listOf("/tmp/nova", "/tmp/luna"), reg.load().map { it.dir })
        assertEquals(listOf("folders.json"), d.list()!!.toList(), "no temporary file is left")
        // a crash in the middle of an older write cannot empty the list any more: a half-written temporary file is not the list
        File(d, "folders.json.123.tmp").writeText("[{\"dir\":\"/tm")
        assertEquals(2, SyncRegistry(file).load().size)
        d.deleteRecursively()
    }
}
