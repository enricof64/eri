// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data.sms

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import androidx.core.content.edit
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.NetworkType
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import io.github.enricof64.eri.messaggi.MessaggiContainer
import io.github.enricof64.eri.messaggi.messaggiContainer
import io.github.enricof64.eri.shared.net.BrainApiException
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.FlowPreview
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.debounce
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * The switch «Copy my SMS to my private server» (OFF until the person turns it on), the watermark and the
 * last status, in app-private preferences (no message text, nothing backed up). Every field is also a flow
 * so the Settings card and the coordinator react to changes.
 */
class PrefsPhoneSmsSyncStore(context: Context) : PhoneSmsSyncStore {
    private val prefs = context.applicationContext.getSharedPreferences("messaggi_sms_sync", Context.MODE_PRIVATE)
    private val _enabled = MutableStateFlow(prefs.getBoolean(KEY_ENABLED, false))
    private val _status = MutableStateFlow(read())

    val enabled: StateFlow<Boolean> = _enabled.asStateFlow()
    val status: StateFlow<PhoneSmsSyncStatus> = _status.asStateFlow()

    fun setEnabled(value: Boolean) {
        prefs.edit { putBoolean(KEY_ENABLED, value) }
        _enabled.value = value
    }

    /** After the server copy was erased: start from nothing, so turning the copy back on re-uploads. */
    fun resetProgress() {
        prefs.edit { remove(KEY_UP_TO); remove(KEY_LAST_SYNC); remove(KEY_ERROR) }
        _status.value = read()
    }

    private fun read() = PhoneSmsSyncStatus(
        lastSyncMillis = prefs.getLong(KEY_LAST_SYNC, 0),
        syncedUpToMillis = prefs.getLong(KEY_UP_TO, 0),
        lastError = prefs.getString(KEY_ERROR, null)?.let { runCatching { SyncError.valueOf(it) }.getOrNull() },
    )

    override var syncedUpToMillis: Long
        get() = prefs.getLong(KEY_UP_TO, 0)
        set(v) { prefs.edit { putLong(KEY_UP_TO, v) }; _status.value = read() }
    override var lastSyncMillis: Long
        get() = prefs.getLong(KEY_LAST_SYNC, 0)
        set(v) { prefs.edit { putLong(KEY_LAST_SYNC, v) }; _status.value = read() }
    override var lastError: SyncError?
        get() = read().lastError
        set(v) { prefs.edit { if (v == null) remove(KEY_ERROR) else putString(KEY_ERROR, v.name) }; _status.value = read() }

    private companion object {
        const val KEY_ENABLED = "enabled"
        const val KEY_UP_TO = "up_to"
        const val KEY_LAST_SYNC = "last_sync"
        const val KEY_ERROR = "error"
    }
}

/** Maps a failed call to a calm status code. */
internal fun classifySyncError(e: Throwable): SyncError = when {
    e is BrainApiException && (e.code == "no_profile" || e.code == "no_token") -> SyncError.NOT_LINKED
    e is BrainApiException && e.code == "network" -> SyncError.OFFLINE
    e is BrainApiException && (e.status == 401 || e.status == 403) -> SyncError.REFUSED
    e is BrainApiException && e.code == "phone_sms.not_migrated" -> SyncError.SERVER_NOT_READY
    e is BrainApiException && e.status == 503 -> SyncError.SERVER_NOT_READY
    else -> SyncError.SERVER
}

/**
 * Wires [PhoneSmsSync] into the app: while the copy switch, «Read SMS from this phone» and a linked server
 * profile are all on, a change of the phone's SMS (debounced) triggers one upload pass; the periodic worker
 * ([PhoneSmsSyncWork]) covers the app being closed and resumes after an offline period.
 */
class PhoneSmsSyncCoordinator(private val app: MessaggiContainer) {
    val sync = PhoneSmsSync(
        uploader = { items -> app.repository.api().phoneSmsBatch(items) },
        store = app.phoneSmsSyncStore,
        classify = ::classifySyncError,
    )

    private val started = java.util.concurrent.atomic.AtomicBoolean(false)

    @OptIn(FlowPreview::class)
    fun start() {
        if (!started.compareAndSet(false, true)) return
        app.scope.launch {
            combine(app.localSms.state, app.phoneSmsSyncStore.enabled, app.profiles.state) { sms, on, _ -> Triple(sms, on, Unit) }
                .debounce(DEBOUNCE_MILLIS)
                .collect { (sms, on, _) ->
                    if (!on || !sms.active || !sms.loaded) return@collect
                    runPass(sms.messages)
                }
        }
    }

    /** One pass over [rows]; also records «not linked» without any network call. */
    suspend fun runPass(rows: List<io.github.enricof64.eri.messaggi.domain.sms.LocalSmsMessage>) {
        if (app.profiles.state.value.active == null) {
            app.phoneSmsSyncStore.lastError = SyncError.NOT_LINKED
            return
        }
        sync.run(rows)
    }

    private companion object { const val DEBOUNCE_MILLIS = 5_000L }
}

/** Keeps the periodic upload job aligned with the switches; enqueued only while everything is on, and only on a network. */
object PhoneSmsSyncWork {
    private const val WORK_NAME = "messaggi-sms-server-sync"

    fun sync(context: Context) {
        val app = context.applicationContext
        val c = app.messaggiContainer
        val wanted = c.phoneSmsSyncStore.enabled.value && c.localSmsSettings.enabled &&
            app.checkSelfPermission(Manifest.permission.READ_SMS) == PackageManager.PERMISSION_GRANTED
        val wm = WorkManager.getInstance(app)
        if (!wanted) { wm.cancelUniqueWork(WORK_NAME); return }
        val request = PeriodicWorkRequestBuilder<PhoneSmsSyncWorker>(1, TimeUnit.HOURS)
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).setRequiresBatteryNotLow(true).build())
            .build()
        wm.enqueueUniquePeriodicWork(WORK_NAME, ExistingPeriodicWorkPolicy.KEEP, request)
    }
}

class PhoneSmsSyncWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val c = applicationContext.messaggiContainer
        if (!c.phoneSmsSyncStore.enabled.value || !c.localSmsSettings.enabled) return Result.success()
        if (applicationContext.checkSelfPermission(Manifest.permission.READ_SMS) != PackageManager.PERMISSION_GRANTED) return Result.success()
        val rows = withContext(Dispatchers.IO) { c.smsReader.readRecent(smsLimit = 3000, mmsLimit = 300) }
        runCatching { c.phoneSmsSyncCoordinator.runPass(rows) }
        return Result.success() // a failure is retried by the next period; the watermark keeps the queue
    }
}
