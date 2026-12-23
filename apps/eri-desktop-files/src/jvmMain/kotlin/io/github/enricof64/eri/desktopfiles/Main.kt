// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import androidx.compose.ui.unit.DpSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Window
import androidx.compose.ui.window.application
import androidx.compose.ui.window.rememberWindowState

/** ERI Files on the Mac. `ERI_FILES_HOME` moves the app's own folder (tests and demos use a scratch one). */
fun main() {
    val dirs = System.getenv("ERI_FILES_HOME")?.let { AppDirs(java.io.File(it)) } ?: AppDirs.default()
    val container = MacContainer(dirs.ensure())
    val engine = SyncEngine(SyncRegistry(dirs.folders), SyncEngine::find)
    Runtime.getRuntime().addShutdownHook(Thread { engine.stopAll() })
    application {
        Window(onCloseRequest = { engine.stopAll(); exitApplication() }, title = "ERI Files", state = rememberWindowState(size = DpSize(1100.dp, 760.dp))) {
            MacApp(container, engine)
        }
    }
}
