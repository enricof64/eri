// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.share

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.util.Log
import androidx.core.content.pm.ShortcutInfoCompat
import androidx.core.content.pm.ShortcutManagerCompat
import androidx.core.graphics.drawable.IconCompat
import io.github.enricof64.eri.chat.MainActivity
import io.github.enricof64.eri.chat.widget.QuickWidgetAgents
import io.github.enricof64.eri.shared.history.ChatAgent
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/**
 * A new chat waiting for the main screen (share sheet → MainActivity). Kept in
 * memory: the hand-over happens within the same process, a second later.
 */
object ChatRequestInbox {
    private val _pending = MutableStateFlow<ChatRequest?>(null)
    val pending: StateFlow<ChatRequest?> = _pending.asStateFlow()

    fun post(r: ChatRequest) { _pending.value = r }

    /** The request, once. */
    fun take(): ChatRequest? = _pending.value.also { _pending.value = null }
}

/**
 * The recent agents of the active profile as dynamic shortcuts: long press on
 * the ERI Chat icon (a new chat with the agent) and Direct Share targets in
 * the system share sheet (category [SHARE_CATEGORY], `res/xml/shortcuts.xml`).
 * The same agents feed the «ERI rapido» widget ([QuickWidgetAgents]).
 */
object AgentShortcuts {
    const val SHARE_CATEGORY = "io.github.enricof64.eri.chat.category.SHARE_TARGET"
    private const val TAG = "ChatShortcuts"
    private var lastPublished: List<String>? = null

    fun publish(context: Context, profileId: String, agents: List<ChatAgent>) {
        val picked = ShareRouter.recent(agents, AgentShortcutIds.MAX)
        QuickWidgetAgents.save(context, profileId, picked)
        val key = listOf(profileId) + picked.map { "${it.id}:${it.name}:${it.emoji}:${it.color}" }
        if (key == lastPublished) return
        lastPublished = key
        runCatching {
            val max = ShortcutManagerCompat.getMaxShortcutCountPerActivity(context).coerceAtLeast(1)
            val list = picked.take(minOf(max, AgentShortcutIds.MAX)).mapIndexed { rank, a ->
                ShortcutInfoCompat.Builder(context, AgentShortcutIds.encode(profileId, a.id))
                    .setShortLabel(a.name.ifBlank { "Agent" }.take(24))
                    .setLongLabel(a.name.ifBlank { "Agent" }.take(48))
                    .setIcon(icon(a))
                    .setIntent(MainActivity.newChatIntent(context, profileId = profileId, agentId = a.id).setAction(MainActivity.ACTION_NEW_CHAT))
                    .setCategories(setOf(SHARE_CATEGORY))
                    .setLongLived(true)
                    .setRank(rank)
                    .build()
            }
            ShortcutManagerCompat.setDynamicShortcuts(context, list)
        }.onFailure { Log.w(TAG, "shortcuts not published: ${it.javaClass.simpleName}") }
    }

    /** No profile any more (logout): no shortcuts pointing at it. */
    fun clear(context: Context) {
        lastPublished = null
        runCatching { ShortcutManagerCompat.removeAllDynamicShortcuts(context) }
        QuickWidgetAgents.clear(context)
    }

    /** The agent's emoji on its colour (adaptive icon: the safe zone is the central 66 %). */
    private fun icon(a: ChatAgent): IconCompat {
        val size = 216
        val bmp = Bitmap.createBitmap(size, size, Bitmap.Config.ARGB_8888)
        val c = Canvas(bmp)
        val bg = runCatching { Color.parseColor(a.color ?: "") }.getOrDefault(Color.parseColor("#3A3F5C"))
        c.drawColor(bg)
        val label = a.emoji?.takeIf { it.isNotBlank() } ?: a.name.take(1).uppercase().ifEmpty { "•" }
        val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            textSize = size * 0.36f
            textAlign = Paint.Align.CENTER
            color = Color.WHITE
        }
        val y = size / 2f - (paint.descent() + paint.ascent()) / 2f
        c.drawText(label, size / 2f, y, paint)
        return IconCompat.createWithAdaptiveBitmap(bmp)
    }
}
