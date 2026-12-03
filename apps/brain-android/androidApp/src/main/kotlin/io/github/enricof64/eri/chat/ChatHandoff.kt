// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.util.Log
import androidx.core.net.toUri
import io.github.enricof64.eri.BuildConfig
import io.github.enricof64.eri.shared.nav.ChatLink

/**
 * Hand-off of a conversation to the chat app (package [BuildConfig.CHAT_PACKAGE]).
 *
 * Always an explicit intent: `ACTION_VIEW brain://chat/<id>` restricted to the
 * chat app's package, so no other app can catch it, and the id is checked
 * ([ChatLink.isValidId]) before it leaves. The chat app checks it again and uses
 * its own login (token): the link carries no credential.
 */
object ChatHandoff {
    private const val TAG = "BrainChatHandoff"

    val chatPackage: String get() = BuildConfig.CHAT_PACKAGE

    fun isInstalled(context: Context): Boolean = try {
        context.packageManager.getPackageInfo(chatPackage, 0)
        true
    } catch (_: PackageManager.NameNotFoundException) {
        false
    }

    /** The intent that opens [conversationId] in the chat app, or null for an invalid id. */
    fun conversationIntent(conversationId: String?): Intent? {
        val uri = ChatLink.conversationUri(conversationId) ?: return null
        return Intent(Intent.ACTION_VIEW, uri.toUri())
            .setPackage(chatPackage)
            // an open chat app gets onNewIntent (warm start) instead of a second copy
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)
    }

    /** Opens the ERI Code session [sessionId] (`brain://code/<id>`) in the chat app's «Code». */
    fun openCode(context: Context, sessionId: String?, spaceId: String? = null): Boolean {
        val base = ChatLink.codeUri(sessionId) ?: return false
        // SPEC §54.6: the space travels with the link, the chat app switches to it first
        val uri = spaceId?.takeIf(io.github.enricof64.eri.shared.spaces.SpaceRules::isValidId)
            ?.let { base + (if ('?' in base) "&" else "?") + "space=" + io.github.enricof64.eri.shared.nav.BrainUri.percentEncode(it) } ?: base
        val intent = Intent(Intent.ACTION_VIEW, uri.toUri()).setPackage(chatPackage)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        return try {
            context.startActivity(intent)
            true
        } catch (e: ActivityNotFoundException) {
            Log.i(TAG, "chat app not found: ${e.message}")
            false
        } catch (e: SecurityException) {
            Log.w(TAG, "chat app refused the link: ${e.message}")
            false
        }
    }

    /**
     * Opens the Projects area of the chat app (SPEC §832): the invitations waiting for an answer ([invites]) or the folder
     * [folderId]. The Accept / Decline cards live there, not in ERI Brain. False when an id is invalid or the app is missing.
     */
    fun openProjects(context: Context, folderId: String?, invites: Boolean): Boolean {
        val uri = ChatLink.projectsUri(folderId, invites) ?: return false
        val intent = Intent(Intent.ACTION_VIEW, uri.toUri()).setPackage(chatPackage)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        return try {
            context.startActivity(intent)
            true
        } catch (e: ActivityNotFoundException) {
            Log.i(TAG, "chat app not found: ${e.message}")
            false
        } catch (e: SecurityException) {
            Log.w(TAG, "chat app refused the link: ${e.message}")
            false
        }
    }

    /** Opens [conversationId] in the chat app. False when the id is invalid or the app is missing. */
    fun open(context: Context, conversationId: String?): Boolean {
        val intent = conversationIntent(conversationId) ?: return false
        return try {
            context.startActivity(intent)
            true
        } catch (e: ActivityNotFoundException) {
            Log.i(TAG, "chat app not found: ${e.message}")
            false
        } catch (e: SecurityException) {
            Log.w(TAG, "chat app refused the link: ${e.message}")
            false
        }
    }
}
