// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.store

import androidx.sqlite.SQLiteConnection
import androidx.sqlite.driver.NativeSQLiteDriver
import androidx.sqlite.execSQL
import kotlinx.cinterop.ExperimentalForeignApi
import platform.Foundation.NSFileManager
import platform.Foundation.NSTemporaryDirectory
import platform.Foundation.NSUUID

/** A fresh database path in the simulator's temp folder, in a sub-folder that does not exist yet. */
fun freshDbPath(name: String): String {
    val dir = NSTemporaryDirectory().trimEnd('/') + "/store-test-" + NSUUID().UUIDString
    return "$dir/sub/$name"
}

fun fileExists(path: String) = NSFileManager.defaultManager.fileExistsAtPath(path)

/** A raw connection, independent of [openIosSqlDb]: what the "old app" wrote the fixture with. */
@OptIn(ExperimentalForeignApi::class)
fun rawConnection(path: String): SQLiteConnection {
    val slash = path.lastIndexOf('/')
    NSFileManager.defaultManager.createDirectoryAtPath(path.substring(0, slash), true, null, null)
    return NativeSQLiteDriver().open(path)
}

fun SQLiteConnection.exec(sql: String) = execSQL(sql)

fun SQLiteConnection.setUserVersion(v: Int) = execSQL("PRAGMA user_version = $v")
