// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail.app

import android.content.Context
import android.content.Intent
import android.os.Build
import android.provider.Settings
import androidx.core.app.NotificationManagerCompat
import androidx.fragment.app.FragmentActivity
import io.github.enricof64.eri.core.push.AppNotifications
import io.github.enricof64.eri.mail.app.push.MailAlertLogic
import io.github.enricof64.eri.mail.app.push.MailPushManager
import io.github.enricof64.eri.mail.app.sync.MailAlertPrefs
import io.github.enricof64.eri.mail.app.sync.MailSyncScheduler
import io.github.enricof64.eri.mailui.MailAlertStatus
import io.github.enricof64.eri.mailui.MailAlerts
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch

/** The Settings section «New mail» on Android: the UnifiedPush alert (needs the notification permission and a distributor) and the periodic check. */
class AndroidMailAlerts(
    private val context: Context,
    private val scope: CoroutineScope,
    private val prefs: MailAlertPrefs,
    /** The activity on screen, for the distributor picker. */
    private val activity: () -> FragmentActivity?,
    /** Asks for POST_NOTIFICATIONS on the activity on screen (Android 13+); the answer comes back to [onPermissionResult]. */
    private val askPermission: () -> Unit,
) : MailAlerts {
    private val _push = MutableStateFlow(false)
    override val pushOn: StateFlow<Boolean> = _push.asStateFlow()
    private val _status = MutableStateFlow(MailAlertStatus.NONE)
    override val pushStatus: StateFlow<MailAlertStatus> = _status.asStateFlow()
    private val _blocked = MutableStateFlow(false)
    override val permissionBlocked: StateFlow<Boolean> = _blocked.asStateFlow()
    private val _sync = MutableStateFlow(prefs.syncOn)
    override val syncOn: StateFlow<Boolean> = _sync.asStateFlow()

    init {
        scope.launch(Dispatchers.Main.immediate) { MailPushManager.state.collect { recompute() } }
    }

    private fun recompute() {
        val st = MailPushManager.state.value
        _push.value = st.enabled
        val reg = st.enabled && st.registered
        if (prefs.pushRegistered != reg) {
            prefs.pushRegistered = reg
            // the fallback follows push until the person chooses: registered = the check stops, unregistered = it comes back
            if (prefs.syncChoice == null) { _sync.value = prefs.syncOn; if (prefs.syncOn) MailSyncScheduler.ensure(context) else MailSyncScheduler.cancel(context) }
        }
        _status.value = MailAlertLogic.status(st.enabled, st.distributorInstalled, AppNotifications.canNotify(context), st.error, st.registered)
    }

    override fun refresh() {
        if (AppNotifications.canNotify(context)) _blocked.value = false
        MailPushManager.refresh(context)
        recompute()
    }

    override fun setPush(on: Boolean) {
        if (!on) { _blocked.value = false; MailPushManager.disable(context); return }
        val sdk13 = Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU
        act(MailAlertLogic.switchOn(sdk13, AppNotifications.hasPermission(context), NotificationManagerCompat.from(context).areNotificationsEnabled()))
    }

    private fun act(step: MailAlertLogic.SwitchOn) {
        when (step) {
            MailAlertLogic.SwitchOn.ASK -> askPermission()
            MailAlertLogic.SwitchOn.BLOCKED -> _blocked.value = true
            MailAlertLogic.SwitchOn.ENABLE -> { _blocked.value = false; enable() }
        }
    }

    override fun openNotificationSettings() {
        val intent = Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE, context.packageName)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        runCatching { (activity() ?: context).startActivity(intent) }
    }

    /** The answer of the permission prompt. A refusal leaves the alert off (the switch stays where it was) and the screen says why. */
    fun onPermissionResult(granted: Boolean) = act(MailAlertLogic.afterAnswer(granted))

    private fun enable() {
        activity()?.let { MailPushManager.enable(it) { } }
    }

    private val _preview = MutableStateFlow(prefs.showPreview)
    override val previewOn: StateFlow<Boolean> = _preview.asStateFlow()
    override fun setPreview(on: Boolean) { prefs.showPreview = on; _preview.value = on }

    override fun setSync(on: Boolean) {
        prefs.syncOn = on
        _sync.value = on
        if (on) MailSyncScheduler.ensure(context) else MailSyncScheduler.cancel(context)
    }
}
