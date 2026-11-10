package io.github.enricof64.eri.messaggi

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import io.github.enricof64.eri.messaggi.domain.LaunchTarget
import io.github.enricof64.eri.messaggi.ui.MessaggiApp
import io.github.enricof64.eri.ui.theme.BrainAppTheme

class MainActivity : ComponentActivity() {
    // No custom rationale screen (P3 punch list point 4): this is a personal app for Enrico
    // only, the system prompt is enough, and the whole point of AndroidContactNameResolver is
    // that the app works fine — just with un-matched bridge names — if this is ever denied.
    // On a grant, warm the resolver's cache right away (off the sync loop's lock — see
    // MessaggiContainer.preloadContacts) instead of waiting for the first message that needs it.
    //
    // READ_PHONE_STATE rides along with it (Obj 2): it is what `NativeSmsSims` needs just to
    // LIST the active SIMs and tell which one is Italian — read-only and as low-stakes as
    // READ_CONTACTS, so it is requested the same way, upfront. SEND_SMS itself is NOT requested
    // here: that one is a real "send a text message" grant, asked for lazily the first time
    // Enrico actually confirms a destination on the native-SMS chip (see `MessaggiApp`'s
    // `ComposerHost`) — asking for it before the composer even opens would be asking before
    // there is anything to explain it with.
    //
    // POST_NOTIFICATIONS also rides along (push notifications module): that module's own
    // AndroidManifest comment explicitly left the runtime prompt to "another change's routing
    // work" — this is it. Only exists from Android 13 (`AppNotifications.canNotify` already
    // guards the read side the same way); a push still registers and arrives without the grant,
    // `AppNotifications` just skips showing it.
    private val requestStartupPermissions = registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { granted ->
        if (granted[Manifest.permission.READ_CONTACTS] == true) applicationContext.messaggiContainer.preloadContacts()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        val startupPermissions = buildList {
            add(Manifest.permission.READ_CONTACTS)
            add(Manifest.permission.READ_PHONE_STATE)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) add(Manifest.permission.POST_NOTIFICATIONS)
        }
        val missing = startupPermissions.filter { checkSelfPermission(it) != PackageManager.PERMISSION_GRANTED }
        if (missing.isNotEmpty()) {
            requestStartupPermissions.launch(missing.toTypedArray())
        }
        if (checkSelfPermission(Manifest.permission.READ_CONTACTS) == PackageManager.PERMISSION_GRANTED) {
            applicationContext.messaggiContainer.preloadContacts()
        }
        // Only on a genuinely fresh start (never on a config-change/process-death recreation):
        // after process death Android hands this `onCreate` the SAME original intent again, and
        // re-running a `room_id`/`compose_number` request then would re-open a room that is
        // already open, or — far worse for `compose_number` — fire a second, redundant
        // `start-chat` the first run may have already sent (see MessaggiViewModel). A genuinely
        // new launch into an already-running task instead arrives via onNewIntent below
        // (launchMode="singleTop" in the manifest), never back through here.
        if (savedInstanceState == null) consumeLaunchIntent(intent)
        setContent {
            BrainAppTheme {
                Surface(color = MaterialTheme.colorScheme.background) {
                    MessaggiApp(applicationContext.messaggiContainer)
                }
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        consumeLaunchIntent(intent)
    }

    /** Reads [LaunchTarget.EXTRA_ROOM_ID] (a notification tap — a different PR owns producing
     * it) / [LaunchTarget.EXTRA_COMPOSE_NUMBER] (`app-phone`'s "ERI Messaggi" row, Obj 4) and
     * hands the result to [io.github.enricof64.eri.messaggi.MessaggiContainer.pendingLaunch] for
     * `MessaggiApp` to act on once signed in. Extras are stripped right away so a later
     * `getIntent()` read (there is none today, but a future one would otherwise silently replay
     * this) can never see them again. */
    private fun consumeLaunchIntent(intent: Intent) {
        val target = LaunchTarget.from(
            intent.getStringExtra(LaunchTarget.EXTRA_ROOM_ID),
            intent.getStringExtra(LaunchTarget.EXTRA_COMPOSE_NUMBER),
        ) ?: return
        intent.removeExtra(LaunchTarget.EXTRA_ROOM_ID)
        intent.removeExtra(LaunchTarget.EXTRA_COMPOSE_NUMBER)
        applicationContext.messaggiContainer.pendingLaunch.value = target
    }

    // The sync loop runs only while the app is visible (SPEC for this phase: no
    // push, no background sync — see MatrixSyncEngine).
    override fun onStart() {
        super.onStart()
        applicationContext.messaggiContainer.engine.start()
    }

    override fun onStop() {
        applicationContext.messaggiContainer.engine.stop()
        super.onStop()
    }
}
