// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.toComposeImageBitmap
import kotlinx.cinterop.BetaInteropApi
import kotlinx.cinterop.ExperimentalForeignApi
import kotlinx.cinterop.addressOf
import kotlinx.cinterop.convert
import kotlinx.cinterop.usePinned
import kotlinx.cinterop.useContents
import io.github.enricof64.eri.files.FilesError
import platform.CoreGraphics.CGSizeMake
import platform.Foundation.NSApplicationSupportDirectory
import platform.Foundation.NSData
import platform.Foundation.NSDate
import platform.Foundation.NSFileModificationDate
import platform.Foundation.timeIntervalSince1970
import platform.Foundation.NSFileHandle
import platform.Foundation.fileHandleForReadingAtPath
import platform.Foundation.fileHandleForWritingAtPath
import platform.Foundation.NSFileManager
import platform.Foundation.NSFileSize
import platform.Foundation.NSNumber
import platform.Foundation.NSSearchPathForDirectoriesInDomains
import platform.Foundation.NSURL
import platform.Foundation.NSURLIsExcludedFromBackupKey
import platform.Foundation.NSUserDomainMask
import platform.Foundation.create
import platform.Foundation.dataWithContentsOfFile
import platform.UIKit.UIApplication
import platform.UIKit.UIGraphicsBeginImageContextWithOptions
import platform.UIKit.UIGraphicsEndImageContext
import platform.UIKit.UIGraphicsGetImageFromCurrentImageContext
import platform.UIKit.UIColor
import platform.UIKit.UIImage
import platform.UIKit.UIRectFill
import platform.UIKit.UIImagePNGRepresentation
import platform.UIKit.UISceneActivationStateForegroundActive
import platform.UIKit.UIViewController
import platform.UIKit.UIWindow
import platform.UIKit.UIWindowScene
import platform.posix.memcpy
import org.jetbrains.skia.Image as SkiaImage

/** The Foundation plumbing of the iOS host, in one place: files, bytes, pictures and the view controller to present from. */
@OptIn(ExperimentalForeignApi::class, BetaInteropApi::class)
internal object IosFiles {
    private val fm get() = NSFileManager.defaultManager

    /** `Application Support/ERIFiles/<sub>`: not Caches (a pinned file must survive a purge), excluded from the iCloud backup (it is a copy of the server). */
    fun appDir(sub: String): String {
        val base = (NSSearchPathForDirectoriesInDomains(NSApplicationSupportDirectory, NSUserDomainMask, true).firstOrNull() as? String) ?: "/tmp"
        val root = "$base/ERIFiles"
        val dir = "$root/$sub"
        fm.createDirectoryAtPath(dir, true, null, null)
        NSURL.fileURLWithPath(root).setResourceValue(NSNumber(bool = true), NSURLIsExcludedFromBackupKey, null)
        return dir
    }

    fun exists(path: String) = fm.fileExistsAtPath(path)

    fun size(path: String): Long = (fm.attributesOfItemAtPath(path, null)?.get(NSFileSize) as? NSNumber)?.longLongValue ?: 0L

    fun delete(path: String) { fm.removeItemAtPath(path, null) }

    /** The names inside [path] (empty when there is none). */
    fun list(path: String): List<String> = (fm.contentsOfDirectoryAtPath(path, null) ?: emptyList<Any?>()).mapNotNull { it as? String }

    /** When [path] was last modified, in epoch milliseconds (now when unknown: an unreadable date never expires a file). */
    fun modifiedMs(path: String): Long =
        (fm.attributesOfItemAtPath(path, null)?.get(NSFileModificationDate) as? NSDate)
            ?.let { (it.timeIntervalSince1970 * 1000).toLong() } ?: Long.MAX_VALUE

    fun mkdirs(path: String) { fm.createDirectoryAtPath(path, true, null, null) }

    fun move(from: String, to: String): Boolean { fm.removeItemAtPath(to, null); return fm.moveItemAtPath(from, to, null) }

    fun copy(from: String, to: String): Boolean { fm.removeItemAtPath(to, null); return fm.copyItemAtPath(from, to, null) }

    /**
     * Appends [bytes] to [path] (created when missing). A write that fails (a full disk) is a [FilesError.LocalCopy], never silence:
     * the result of every Foundation call is checked, and the file must have grown by exactly [bytes]. It may hold a partial tail
     * after a failure: the caller removes the file.
     */
    fun append(path: String, bytes: ByteArray) {
        if (!exists(path) && !fm.createFileAtPath(path, null, null)) throw FilesError.LocalCopy("cannot create the file")
        val before = size(path)
        val h = NSFileHandle.fileHandleForWritingAtPath(path) ?: throw FilesError.LocalCopy("cannot open the file for writing")
        val written = try {
            h.seekToEndReturningOffset(null, null) && h.writeData(bytes.toNSData(), null)
        } finally {
            h.closeAndReturnError(null)
        }
        if (!written || size(path) != before + bytes.size) throw FilesError.LocalCopy("the write did not complete")
    }

    /** Up to [max] bytes of [path] from [offset]; empty when the file is gone. */
    fun read(path: String, offset: Long, max: Int): ByteArray {
        val h = NSFileHandle.fileHandleForReadingAtPath(path) ?: return ByteArray(0)
        return try { h.seekToOffset(offset.toULong(), null); h.readDataUpToLength(max.toULong(), null)?.toByteArray() ?: ByteArray(0) } finally { h.closeAndReturnError(null) }
    }

    fun readAll(path: String): ByteArray? = NSData.dataWithContentsOfFile(path)?.toByteArray()

    /** A picture (HEIC included: UIKit decodes what Skia may not) as a Compose bitmap, at most [maxSide] px on the long side. */
    fun decodeImage(path: String, maxSide: Double = 2048.0): ImageBitmap? {
        val img = UIImage.imageWithContentsOfFile(path) ?: return null
        return toBitmap(img, maxSide)
    }

    fun toBitmap(img: UIImage, maxSide: Double, whiteBackground: Boolean = false): ImageBitmap? {
        val (w, h) = img.size.useContents { width to height }
        if (w <= 0.0 || h <= 0.0) return null
        val scale = minOf(1.0, maxSide / maxOf(w, h))
        UIGraphicsBeginImageContextWithOptions(CGSizeMake(w * scale, h * scale), whiteBackground, 1.0)
        if (whiteBackground) { UIColor.whiteColor.setFill(); UIRectFill(platform.CoreGraphics.CGRectMake(0.0, 0.0, w * scale, h * scale)) }
        img.drawInRect(platform.CoreGraphics.CGRectMake(0.0, 0.0, w * scale, h * scale))
        val flat = UIGraphicsGetImageFromCurrentImageContext()
        UIGraphicsEndImageContext()
        val png = UIImagePNGRepresentation(flat ?: img)?.toByteArray() ?: return null
        return runCatching { SkiaImage.makeFromEncoded(png).toComposeImageBitmap() }.getOrNull()
    }

    /** The view controller to present from: the key window of the foreground scene (`keyWindow` is nil in a scene-based app). */
    fun topViewController(): UIViewController? {
        val scenes = UIApplication.sharedApplication.connectedScenes.filterIsInstance<UIWindowScene>()
        val scene = scenes.firstOrNull { it.activationState == UISceneActivationStateForegroundActive } ?: scenes.firstOrNull()
        val window = scene?.windows?.filterIsInstance<UIWindow>()?.firstOrNull { it.isKeyWindow() } ?: scene?.windows?.firstOrNull() as? UIWindow
        var top: UIViewController? = window?.rootViewController
        while (top?.presentedViewController != null) top = top.presentedViewController
        return top
    }
}

@OptIn(ExperimentalForeignApi::class, BetaInteropApi::class)
internal fun ByteArray.toNSData(): NSData =
    if (isEmpty()) NSData() else usePinned { NSData.create(bytes = it.addressOf(0), length = size.convert()) }

@OptIn(ExperimentalForeignApi::class)
internal fun NSData.toByteArray(): ByteArray {
    val n = length.toInt()
    val out = ByteArray(n)
    if (n > 0) out.usePinned { memcpy(it.addressOf(0), bytes, length) }
    return out
}
