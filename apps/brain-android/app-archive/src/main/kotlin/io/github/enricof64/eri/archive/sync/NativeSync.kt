// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.sync

/**
 * The JNI face of `liberi_sync_ffi.so` (rust/crates/eri-sync-ffi, built with `--features jni`). The names of the `external` functions
 * are fixed by the exports `Java_io_github_enricof64_eri_archive_sync_NativeSync_*`: do not rename this object or its package.
 */
object NativeSync : SyncEngine {
    private val loaded: Boolean = runCatching { System.loadLibrary("eri_sync_ffi") }.isSuccess
    private const val ABI = 1

    override val available: Boolean get() = loaded && runCatching { abiVersion() == ABI }.getOrDefault(false)

    @JvmStatic external fun abiVersion(): Int
    @JvmStatic external fun pass(config: String): String
    @JvmStatic external fun status(dir: String): String

    override fun runPass(configJson: String): String = pass(configJson)
    override fun readStatus(dir: String): String = status(dir)
}
