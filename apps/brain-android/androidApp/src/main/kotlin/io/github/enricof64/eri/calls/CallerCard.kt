// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.calls

import android.annotation.SuppressLint
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.graphics.PixelFormat
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.util.Log
import android.view.Gravity
import android.view.WindowManager
import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.platform.ComposeView
import androidx.compose.ui.platform.ViewCompositionStrategy
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleRegistry
import androidx.lifecycle.setViewTreeLifecycleOwner
import androidx.savedstate.SavedStateRegistry
import androidx.savedstate.SavedStateRegistryController
import androidx.savedstate.SavedStateRegistryOwner
import androidx.savedstate.setViewTreeSavedStateRegistryOwner
import io.github.enricof64.eri.R
import io.github.enricof64.eri.container
import io.github.enricof64.eri.push.Notifier
import io.github.enricof64.eri.shared.calls.CallDirection
import io.github.enricof64.eri.shared.calls.PhoneNumbers
import io.github.enricof64.eri.shared.model.CallerContactCreate
import io.github.enricof64.eri.shared.model.CallerIndexEntry
import io.github.enricof64.eri.shared.model.CallerInfo
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.ui.theme.BrainTheme
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch

/** Cosa mostra la scheda: subito dall'indice locale, poi arricchita dal server. */
data class CardState(
    val number: String,
    val e164: String?,
    val direction: CallDirection,
    val entries: List<CallerIndexEntry> = emptyList(),
    val info: CallerInfo? = null,
    val loading: Boolean = true,
    val offline: Boolean = false,
    val expanded: Boolean = false,
    val creating: Boolean = false,
    val busy: Boolean = false,
    val message: String? = null,
) {
    val name: String? get() = info?.contact?.name?.takeIf { it.isNotBlank() } ?: entries.firstOrNull()?.name?.takeIf { it.isNotBlank() }
    val relation: String? get() = info?.contact?.relation?.takeIf { it.isNotBlank() } ?: entries.firstOrNull()?.relation?.takeIf { it.isNotBlank() }
    val known: Boolean get() = name != null
    val shownNumber: String get() = e164 ?: number
}

/**
 * P7a — la scheda del chiamante sopra la schermata di chiamata.
 *
 * Finestra `TYPE_APPLICATION_OVERLAY` (permesso «Mostra sopra le altre app»),
 * non focalizzabile (i tocchi fuori arrivano al telefono), stile pillola
 * dell'Assist. Senza il permesso: notifica heads-up sul canale «Chiamate».
 * Tutto sul thread principale; la rete nello scope dell'app.
 */
object CallerCard {
    const val CHANNEL_ID = "chiamate"
    private const val NOTIF_ID = 0x7a11
    private const val ENRICH_TIMEOUT_MS = 4_000L

    private val main = Handler(Looper.getMainLooper())
    private var view: ComposeView? = null
    private var owner: OverlayOwner? = null
    private var params: WindowManager.LayoutParams? = null
    private val state = mutableStateOf<CardState?>(null)
    private var job: Job? = null

    /** Il numero della scheda aperta (per ignorare il secondo broadcast uguale). */
    val currentNumber: String? get() = state.value?.number

    fun createChannel(context: Context) {
        val nm = context.getSystemService(NotificationManager::class.java) ?: return
        nm.createNotificationChannel(
            NotificationChannel(CHANNEL_ID, context.getString(io.github.enricof64.eri.R.string.ch_calls_name), NotificationManager.IMPORTANCE_HIGH).apply {
                description = context.getString(io.github.enricof64.eri.R.string.ch_calls_desc)
                setSound(null, null)   // suona già la suoneria
            },
        )
    }

    fun show(context: Context, number: String, direction: CallDirection) {
        val ctx = context.applicationContext
        main.post { showOnMain(ctx, number, direction) }
    }

    fun hide(context: Context) {
        val ctx = context.applicationContext
        main.post {
            job?.cancel(); job = null
            removeView(ctx)
            state.value = null
            NotificationManagerCompat.from(ctx).cancel(NOTIF_ID)
        }
    }

    private fun showOnMain(ctx: Context, number: String, direction: CallDirection) {
        val idx = CallsCore.index(ctx)
        val entries = idx.lookup(number)
        if (entries.any { it.excluded }) {
            Log.i(CallsCore.TAG, "scheda non mostrata: contatto escluso")
            return
        }
        if (PhoneNumbers.same(state.value?.number, number)) return   // broadcast doppio
        job?.cancel()
        state.value = CardState(number, PhoneNumbers.toE164(number), direction, entries)
        val overlay = Settings.canDrawOverlays(ctx)
        if (overlay) addView(ctx) else notifyFallback(ctx)
        job = ctx.container.appScope.launch { enrich(ctx, number, overlay) }
    }

    private suspend fun enrich(ctx: Context, number: String, overlay: Boolean) {
        val res = try {
            val api = CallsCore.api(ctx) ?: throw BrainApiException(0, "no_profile", "no profile") // i18n-ok: internal error code message
            Result.success(api.caller(number, timeoutMs = ENRICH_TIMEOUT_MS))
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            Result.failure(e)
        }
        main.post {
            val cur = state.value ?: return@post
            if (!PhoneNumbers.same(cur.number, number) && cur.number != number) return@post
            res.onSuccess { info ->
                if (info.contact?.excluded == true) { hide(ctx); return@post }
                state.value = cur.copy(info = info, loading = false, offline = false)
            }.onFailure { e ->
                Log.i(CallsCore.TAG, "scheda solo dall'indice locale: ${e.message}")
                state.value = cur.copy(loading = false, offline = true)
            }
            if (!overlay) notifyFallback(ctx)
        }
    }

    // ── finestra ────────────────────────────────────────────────────────────

    @SuppressLint("RtlHardcoded")
    private fun addView(ctx: Context) {
        if (view != null) return
        val wm = ctx.getSystemService(WindowManager::class.java) ?: return
        val density = ctx.resources.displayMetrics.density
        val lp = WindowManager.LayoutParams(
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL or
                WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
            PixelFormat.TRANSLUCENT,
        ).apply {
            gravity = Gravity.TOP or Gravity.CENTER_HORIZONTAL
            y = (72 * density).toInt()
            softInputMode = WindowManager.LayoutParams.SOFT_INPUT_ADJUST_PAN
            title = ctx.getString(R.string.caller_window_title)
        }
        val o = OverlayOwner().also { it.start() }
        val v = ComposeView(ctx).apply {
            setViewTreeLifecycleOwner(o)
            setViewTreeSavedStateRegistryOwner(o)
            setViewCompositionStrategy(ViewCompositionStrategy.DisposeOnDetachedFromWindow)
            setContent {
                BrainTheme {
                    state.value?.let { s ->
                        CallerCardContent(
                            s,
                            maxHeightPx = (ctx.resources.displayMetrics.heightPixels * 0.62f).toInt(),
                            onToggle = { state.value = s.copy(expanded = !s.expanded) },
                            onClose = { hide(ctx) },
                            onStartCreate = { setFocusable(ctx, true); state.value = s.copy(creating = true, expanded = true) },
                            onCancelCreate = { setFocusable(ctx, false); state.value = s.copy(creating = false) },
                            onCreate = { first, last -> createContact(ctx, s.number, first, last) },
                            onOpenApp = { openInApp(ctx, s) },
                        )
                    }
                }
            }
        }
        try {
            wm.addView(v, lp)
            view = v; owner = o; params = lp
        } catch (e: Exception) {
            Log.w(CallsCore.TAG, "overlay rifiutato (${e.message}): ripiego sulla notifica")
            o.stop()
            notifyFallback(ctx)
        }
    }

    private fun setFocusable(ctx: Context, focusable: Boolean) {
        val v = view ?: return
        val lp = params ?: return
        lp.flags = if (focusable) lp.flags and WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE.inv()
        else lp.flags or WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE
        runCatching { ctx.getSystemService(WindowManager::class.java)?.updateViewLayout(v, lp) }
    }

    private fun removeView(ctx: Context) {
        val v = view ?: return
        runCatching { ctx.getSystemService(WindowManager::class.java)?.removeView(v) }
        owner?.stop()
        view = null; owner = null; params = null
    }

    private fun createContact(ctx: Context, number: String, first: String, last: String) {
        val cur = state.value ?: return
        state.value = cur.copy(busy = true, message = null)
        ctx.container.appScope.launch {
            val msg = try {
                val api = CallsCore.api(ctx) ?: throw BrainApiException(0, "no_profile", "no profile") // i18n-ok: internal error code message
                val r = api.createCallerContact(CallerContactCreate(PhoneNumbers.toE164(number) ?: number, first.trim(), last.trim().ifBlank { null }))
                CallsCore.syncIndex(ctx)
                val info = runCatching { api.caller(number, timeoutMs = ENRICH_TIMEOUT_MS) }.getOrNull()
                main.post {
                    setFocusable(ctx, false)
                    state.value = state.value?.copy(info = info ?: state.value?.info, busy = false, creating = false,
                        entries = CallsCore.index(ctx).lookup(number), message = ctx.getString(R.string.caller_created, r.name ?: first))
                }
                return@launch
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                (e as? BrainApiException)?.message ?: e.message ?: ctx.getString(R.string.caller_error_generic)
            }
            main.post { state.value = state.value?.copy(busy = false, message = ctx.getString(R.string.caller_not_created, msg)) }
        }
    }

    private fun openInApp(ctx: Context, s: CardState) {
        val link = "brain://caller?number=" + java.net.URLEncoder.encode(s.shownNumber, "UTF-8")
        runCatching { ctx.startActivity(Notifier.openIntent(ctx, link).addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK)) }
        hide(ctx)
    }

    // ── ripiego: notifica heads-up ──────────────────────────────────────────

    private fun notifyFallback(ctx: Context) {
        val s = state.value ?: return
        if (!Notifier.canNotify(ctx)) return
        val who = s.name ?: s.shownNumber
        val title = ctx.getString(if (s.direction == CallDirection.IN) R.string.caller_notif_incoming else R.string.caller_notif_outgoing, who)
        val c = s.info?.contact
        val lines = listOfNotNull(
            s.relation,
            c?.lastTalk?.text?.let { ctx.getString(R.string.caller_last_time_inline, it) },
            c?.openTasks?.takeIf { it.isNotEmpty() }?.let { t -> ctx.getString(R.string.caller_notif_todo, t.joinToString("; ") { it.title }) },
            c?.birthdayInDays?.takeIf { it in 0..7 }?.let { if (it == 0) ctx.getString(R.string.caller_notif_bday_today) else ctx.getString(R.string.caller_notif_bday_in_days, it) },
            if (!s.known) (if (s.info?.hits?.isNotEmpty() == true) ctx.getString(R.string.caller_notif_unknown_docs, s.info.hits.size) else ctx.getString(R.string.caller_not_in_contacts)) else null,
        )
        val link = "brain://caller?number=" + java.net.URLEncoder.encode(s.shownNumber, "UTF-8")
        val pi = PendingIntent.getActivity(ctx, NOTIF_ID, Notifier.openIntent(ctx, link),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val body = lines.joinToString("\n").ifBlank { if (s.loading) ctx.getString(R.string.caller_notif_searching) else "" }
        val n = NotificationCompat.Builder(ctx, CHANNEL_ID)
            .setSmallIcon(io.github.enricof64.eri.core.designsystem.R.drawable.ic_stat_eri_orb)
            .setContentTitle(title)
            .setContentText(body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(body))
            .setContentIntent(pi)
            .setCategory(NotificationCompat.CATEGORY_CALL)
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setOnlyAlertOnce(true)
            .setAutoCancel(true)
            .setTimeoutAfter(10 * 60_000L)
            .build()
        try {
            NotificationManagerCompat.from(ctx).notify(NOTIF_ID, n)
        } catch (e: SecurityException) {
            Log.w(CallsCore.TAG, "notifica rifiutata: ${e.message}")
        }
    }
}

/** Lifecycle + SavedState per una ComposeView fuori da un'Activity. */
private class OverlayOwner : SavedStateRegistryOwner {
    private val registry = LifecycleRegistry(this)
    private val controller = SavedStateRegistryController.create(this)
    override val lifecycle: Lifecycle get() = registry
    override val savedStateRegistry: SavedStateRegistry get() = controller.savedStateRegistry

    fun start() {
        controller.performRestore(null)
        registry.currentState = Lifecycle.State.RESUMED
    }

    fun stop() {
        registry.currentState = Lifecycle.State.DESTROYED
    }
}
