// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.family

import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.provider.OpenableColumns
import android.util.Log
import io.github.enricof64.eri.shared.share.ShareInput
import io.github.enricof64.eri.shared.share.ShareLimits
import io.github.enricof64.eri.shared.share.SharedItemInfo
import java.io.IOException
import java.io.InputStream

/**
 * What every share target of the family (ERI Brain, ERI Chat) reads from an
 * `ACTION_SEND` / `ACTION_SEND_MULTIPLE` intent. The Activities stay in the
 * apps (their manifests and sheets differ); this is the part that must behave
 * the same everywhere, safety rules included.
 */
object ShareIntake {
    /**
     * Text, subject, files and the sharing app's label. Files: only
     * `content://` of OTHER apps — no `file://` (private paths, tokens
     * included), never the app's own provider.
     */
    fun read(activity: Activity, intent: Intent?, logTag: String): ShareInput {
        val action = intent?.action ?: ""
        val uris = buildList {
            if (action == Intent.ACTION_SEND) intent?.streamExtra()?.let(::add)
            if (action == Intent.ACTION_SEND_MULTIPLE) intent?.streamExtras()?.let(::addAll)
            // some apps put the files only in the ClipData
            if (isEmpty()) intent?.clipData?.let { c -> for (i in 0 until c.itemCount) c.getItemAt(i).uri?.let(::add) }
        }.filter { acceptable(it, activity.packageName) }
        return ShareInput(
            action = action,
            type = intent?.type,
            text = intent?.getCharSequenceExtra(Intent.EXTRA_TEXT)?.toString(),
            subject = intent?.getStringExtra(Intent.EXTRA_SUBJECT),
            items = uris.map { describe(activity, it, logTag) },
            from = referrerLabel(activity),
        )
    }

    /** The file rule above, on its own. */
    fun acceptable(uri: Uri, ownPackage: String): Boolean =
        uri.scheme == "content" && uri.authority?.startsWith(ownPackage) != true

    /** SPEC §165: the label of the app that shared (Activity referrer), best effort; never our own. */
    fun referrerLabel(activity: Activity): String? = runCatching {
        val pkg = activity.referrer?.takeIf { it.scheme == "android-app" }?.host
        val pm = activity.packageManager
        if (pkg.isNullOrEmpty() || pkg == activity.packageName) null
        else {
            val info = if (Build.VERSION.SDK_INT >= 33) pm.getApplicationInfo(pkg, PackageManager.ApplicationInfoFlags.of(0))
            else @Suppress("DEPRECATION") pm.getApplicationInfo(pkg, 0)
            pm.getApplicationLabel(info).toString()
        }
    }.getOrNull()

    private fun describe(activity: Activity, uri: Uri, logTag: String): SharedItemInfo {
        val resolver = activity.contentResolver
        var name: String? = null
        var size: Long? = null
        runCatching {
            resolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE), null, null, null)?.use { c ->
                if (c.moveToFirst()) {
                    c.getColumnIndex(OpenableColumns.DISPLAY_NAME).takeIf { it >= 0 && !c.isNull(it) }?.let { name = c.getString(it) }
                    c.getColumnIndex(OpenableColumns.SIZE).takeIf { it >= 0 && !c.isNull(it) }?.let { size = c.getLong(it) }
                }
            }
        }.onFailure { Log.w(logTag, "metadata not readable: ${it.javaClass.simpleName}") }
        return SharedItemInfo(uri.toString(), name ?: uri.lastPathSegment, runCatching { resolver.getType(uri) }.getOrNull(), size)
    }

    /**
     * The bytes of a shared file, at most [ShareLimits.MAX_FILE_BYTES]: beyond
     * that, an [IOException] with [tooBig] as its message (read in 64 KiB steps,
     * so a huge file never sits in memory whole).
     */
    fun readCapped(inp: InputStream, tooBig: () -> String): ByteArray {
        val out = java.io.ByteArrayOutputStream()
        val buf = ByteArray(64 * 1024)
        var total = 0L
        while (true) {
            val n = inp.read(buf)
            if (n < 0) break
            total += n
            if (total > ShareLimits.MAX_FILE_BYTES) throw IOException(tooBig())
            out.write(buf, 0, n)
        }
        return out.toByteArray()
    }

    @Suppress("DEPRECATION")
    private fun Intent.streamExtra(): Uri? =
        if (Build.VERSION.SDK_INT >= 33) getParcelableExtra(Intent.EXTRA_STREAM, Uri::class.java)
        else getParcelableExtra(Intent.EXTRA_STREAM) as? Uri

    @Suppress("DEPRECATION")
    private fun Intent.streamExtras(): List<Uri>? =
        if (Build.VERSION.SDK_INT >= 33) getParcelableArrayListExtra(Intent.EXTRA_STREAM, Uri::class.java)
        else getParcelableArrayListExtra<Uri>(Intent.EXTRA_STREAM)
}
