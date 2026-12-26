// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail.app

import android.content.Context
import android.os.Build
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
    private val _sync = MutableStateFlow(prefs.syncOn)
    override val syncOn: StateFlow<Boolean> = _sync.asStateFlow()

    init {
        scope.launch(Dispatchers.Main.immediate) { MailPushManager.state.collect { recompute() } }
    }

    private fun recompute() {
        val st = MailPushManager.state.value
        _push.value = st.enabled
        _status.value = MailAlertLogic.status(st.enabled, st.distributorInstalled, AppNotifications.canNotify(context), st.error, st.registered)
    }

    override fun refresh() {
        MailPushManager.refresh(context)
        recompute()
    }

    override fun setPush(on: Boolean) {
        if (!on) { MailPushManager.disable(context); return }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU && !AppNotifications.hasPermission(context)) askPermission() else enable()
    }

    /** The answer of the permission prompt. A refusal leaves the alert off (the switch stays where it was). */
    fun onPermissionResult(granted: Boolean) {
        if (granted) enable()
    }

    private fun enable() {
        activity()?.let { MailPushManager.enable(it) { } }
    }

    override fun setSync(on: Boolean) {
        prefs.syncOn = on
        _sync.value = on
        if (on) MailSyncScheduler.ensure(context) else MailSyncScheduler.cancel(context)
    }
}
