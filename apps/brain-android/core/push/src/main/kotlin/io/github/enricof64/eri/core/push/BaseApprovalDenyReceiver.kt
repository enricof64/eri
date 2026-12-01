// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.core.push

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import io.github.enricof64.eri.shared.model.ApprovalLogic
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch

/**
 * «Nega» on an approval notification, in every app: no unlock (denying runs
 * nothing), the decision with the profile that RECEIVED the push, then the
 * outcome replaces the request. Subclasses (named in each app's manifest,
 * not exported: only the app's own PendingIntent starts them) supply the
 * extras' names, the call and the texts.
 */
abstract class BaseApprovalDenyReceiver : BroadcastReceiver() {
    protected abstract val extraId: String
    protected abstract val extraNonce: String
    protected abstract val extraProfile: String

    protected abstract fun scope(ctx: Context): CoroutineScope

    /** Sends `deny` and returns the outcome (title, body). */
    protected abstract suspend fun deny(ctx: Context, id: String, nonce: String, profileId: String?): Pair<String, String>

    /** The outcome when the server refused (title, body). */
    protected abstract fun refused(ctx: Context, id: String, e: BrainApiException): Pair<String, String>

    /** The outcome when the call did not get through (title, body). */
    protected abstract fun failed(ctx: Context, id: String, e: Exception): Pair<String, String>

    protected abstract fun showOutcome(ctx: Context, id: String, title: String, body: String, profileId: String?)

    override fun onReceive(context: Context, intent: Intent) {
        val id = intent.getStringExtra(extraId)?.takeIf { ApprovalLogic.validId(it) } ?: return
        val nonce = intent.getStringExtra(extraNonce)?.takeIf { ApprovalLogic.validNonce(it) } ?: return
        val profileId = intent.getStringExtra(extraProfile)
        val pending = goAsync()
        val ctx = context.applicationContext
        scope(ctx).launch {
            try {
                val (title, body) = try {
                    deny(ctx, id, nonce, profileId)
                } catch (e: BrainApiException) {
                    refused(ctx, id, e)
                } catch (e: Exception) {
                    failed(ctx, id, e)
                }
                showOutcome(ctx, id, title, body, profileId)
            } finally {
                pending.finish()
            }
        }
    }
}
