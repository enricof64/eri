// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import android.app.KeyguardManager
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.util.Log
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.layout.size
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.core.net.toUri
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import io.github.enricof64.eri.shared.nav.ChatContinuation
import io.github.enricof64.eri.R
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.nav.ChatLink
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.BrainTheme
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.*

/**
 * "Continue in the chat app", started by the Assist pill and by the action of
 * an answer notification. Not exported: only this app starts it.
 *
 * 1. invalid conversation id → nothing (closes);
 * 2. chat app missing → a short card with the download page of the configured
 *    server ([ChatLink.downloadPage]);
 * 3. phone locked → [KeyguardManager.requestDismissKeyguard] first: the
 *    conversation never opens over the lock screen;
 * 4. the Assist's own turns are moved out of the day's quick requests into a
 *    real chat ([ChatContinuation], with this app's token) so they can be continued;
 * 5. explicit intent to the chat app ([ChatHandoff]) and close.
 */
class ContinueInChatActivity : ComponentActivity() {

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (savedInstanceState != null) return finish()
        val id = intent.getStringExtra(EXTRA_CONVERSATION_ID)?.takeIf(ChatLink::isValidId)
        if (id == null) {
            Log.w(TAG, "continue in chat: invalid conversation id, ignored")
            return finish()
        }
        // the action does not auto-cancel like a tap: the conversation is being opened
        io.github.enricof64.eri.push.Notifier.clearConversation(this, id)
        if (!ChatHandoff.isInstalled(this)) {
            val page = ChatLink.downloadPage(runCatching { container.profiles.state.value.active?.serverUrl }.getOrNull())
            Log.i(TAG, "continue in chat: chat app ${ChatHandoff.chatPackage} not installed (download page known=${page != null})")
            setContent { BrainTheme { MissingCard(page) } }
            return
        }
        val from = intent.getStringExtra(EXTRA_FROM_MESSAGE_ID)
        val through = intent.getStringExtra(EXTRA_THROUGH_MESSAGE_ID)
        afterUnlock {
            if (from == null) return@afterUnlock openChat(id)
            setContent { BrainTheme { OpeningCard() } }
            lifecycleScope.launch {
                val target = withTimeoutOrNull(PROMOTE_TIMEOUT_MS) {
                    ChatContinuation.resolve(
                        id, from, through,
                        promote = { cid, req -> container.repository.history().promote(cid, req) },
                        log = { Log.i(TAG, "continue in chat: $it") },
                    )
                } ?: id
                openChat(target)
            }
        }
    }

    private fun openChat(id: String) {
        if (!ChatHandoff.open(this, id)) {
            Toast.makeText(this, getString(R.string.continue_in_chat_failed, getString(R.string.chat_app_name)), Toast.LENGTH_SHORT).show()
        } else {
            Log.i(TAG, "continue in chat: conversation handed to ${ChatHandoff.chatPackage}")
        }
        finish()
    }

    /** The action waiting for the unlock (run once). */
    private var pendingUnlock: (() -> Unit)? = null

    /**
     * Runs [then] at once when unlocked, else after the unlock. The request can
     * be cancelled by the system while the bouncer is still coming up (seen on
     * the emulator), so the card stays with "Unlock" / "Close" and the lock state
     * is also polled while the card is in the foreground (as AssistLockActivity).
     */
    private fun afterUnlock(then: () -> Unit) {
        if (!locked()) return then()
        Log.i(TAG, "continue in chat: phone locked, asking for the unlock")
        pendingUnlock = then
        // A translucent window is not drawn over the lock screen: go opaque first.
        setTranslucent(false)
        setContent { BrainTheme { UnlockCard() } }
        lifecycleScope.launch {
            repeatOnLifecycle(Lifecycle.State.RESUMED) {
                while (pendingUnlock != null) {
                    if (!locked()) runPendingUnlock("lock gone")
                    delay(500)
                }
            }
        }
        window.decorView.post { requestUnlock() }
    }

    private fun locked(): Boolean = getSystemService(KeyguardManager::class.java)?.isKeyguardLocked == true

    private fun runPendingUnlock(why: String) {
        val then = pendingUnlock ?: return
        pendingUnlock = null
        Log.i(TAG, "continue in chat: unlocked ($why)")
        then()
    }

    private fun requestUnlock() {
        val km = getSystemService(KeyguardManager::class.java) ?: return
        km.requestDismissKeyguard(
            this,
            object : KeyguardManager.KeyguardDismissCallback() {
                override fun onDismissSucceeded() = runPendingUnlock("dismiss succeeded")
                override fun onDismissCancelled() { Log.i(TAG, "continue in chat: unlock request cancelled") }
                override fun onDismissError() { Log.w(TAG, "continue in chat: unlock request error") }
            },
        )
    }

    @Composable
    private fun UnlockCard() {
        Box(
            Modifier.fillMaxSize().background(BrainTheme.colors.bg).safeDrawingPadding().padding(20.dp),
            contentAlignment = Alignment.BottomCenter,
        ) {
            Column(
                Modifier.widthIn(max = 560.dp).fillMaxWidth()
                    .background(BrainTheme.colors.s2, RoundedCornerShape(28.dp)).padding(20.dp)
                    .testTag("continue_unlock"),
            ) {
                Text(
                    stringResource(Res.string.continue_in_chat_unlock, stringResource(R.string.chat_app_name)),
                    style = MaterialTheme.typography.titleMedium, color = BrainTheme.colors.t1,
                )
                Spacer(Modifier.height(16.dp))
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.End)) {
                    TextButton(onClick = { pendingUnlock = null; finish() }) { Text(stringResource(Res.string.continue_in_chat_close)) }
                    Button(onClick = ::requestUnlock) { Text(stringResource(Res.string.continue_in_chat_unlock_button)) }
                }
            }
        }
    }

    private fun openPage(page: String) = afterUnlock {
        try {
            startActivity(Intent(Intent.ACTION_VIEW, page.toUri()).addCategory(Intent.CATEGORY_BROWSABLE))
        } catch (e: ActivityNotFoundException) {
            Log.w(TAG, "continue in chat: no browser for the download page: ${e.message}")
        }
        finish()
    }

    @Composable
    private fun OpeningCard() {
        Box(Modifier.fillMaxSize().safeDrawingPadding().padding(20.dp), contentAlignment = Alignment.BottomCenter) {
            Row(
                Modifier.background(BrainTheme.colors.s2, RoundedCornerShape(28.dp)).padding(horizontal = 20.dp, vertical = 14.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp, color = BrainColors.Amber)
                Text(stringResource(Res.string.continue_in_chat_opening, stringResource(R.string.chat_app_name)), color = BrainTheme.colors.t1)
            }
        }
    }

    @Composable
    private fun MissingCard(page: String?) {
        val name = stringResource(R.string.chat_app_name)
        Box(
            Modifier.fillMaxSize().background(Color.Black.copy(alpha = 0.45f)).safeDrawingPadding().padding(20.dp),
            contentAlignment = Alignment.BottomCenter,
        ) {
            Column(
                Modifier.widthIn(max = 560.dp).fillMaxWidth()
                    .background(BrainTheme.colors.s2, RoundedCornerShape(28.dp)).padding(20.dp)
                    .testTag("continue_missing"),
            ) {
                Text(stringResource(Res.string.continue_in_chat_missing_title, name), style = MaterialTheme.typography.titleMedium, color = BrainTheme.colors.t1)
                Spacer(Modifier.height(8.dp))
                Text(
                    if (page != null) stringResource(Res.string.continue_in_chat_missing_body, name)
                    else stringResource(Res.string.continue_in_chat_missing_no_server, name),
                    color = BrainTheme.colors.t2,
                )
                if (page != null) {
                    Spacer(Modifier.height(8.dp))
                    SelectionContainer { Text(page, color = BrainColors.Amber, modifier = Modifier.testTag("continue_download_url")) }
                }
                Spacer(Modifier.height(16.dp))
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.End)) {
                    TextButton(onClick = { finish() }) { Text(stringResource(Res.string.continue_in_chat_close)) }
                    if (page != null) {
                        Button(onClick = { openPage(page) }) { Text(stringResource(Res.string.continue_in_chat_open_download)) }
                    }
                }
            }
        }
    }

    companion object {
        private const val TAG = "BrainChatHandoff"
        const val EXTRA_CONVERSATION_ID = "io.github.enricof64.eri.extra.CONVERSATION_ID"
        /** Stored answers of the Assist's first and last turn: moved into a new chat before opening. */
        const val EXTRA_FROM_MESSAGE_ID = "io.github.enricof64.eri.extra.FROM_MESSAGE_ID"
        const val EXTRA_THROUGH_MESSAGE_ID = "io.github.enricof64.eri.extra.THROUGH_MESSAGE_ID"
        private const val PROMOTE_TIMEOUT_MS = 8_000L

        fun intent(context: Context, conversationId: String, fromMessageId: String? = null, throughMessageId: String? = null): Intent =
            Intent(context, ContinueInChatActivity::class.java)
                .putExtra(EXTRA_CONVERSATION_ID, conversationId)
                .apply {
                    fromMessageId?.let { putExtra(EXTRA_FROM_MESSAGE_ID, it) }
                    throughMessageId?.let { putExtra(EXTRA_THROUGH_MESSAGE_ID, it) }
                }
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
    }
}
