package io.github.enricof64.eri.messaggi

import android.Manifest
import android.content.pm.PackageManager
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import io.github.enricof64.eri.messaggi.ui.MessaggiApp
import io.github.enricof64.eri.ui.theme.BrainAppTheme

class MainActivity : ComponentActivity() {
    // No custom rationale screen (P3 punch list point 4): this is a personal app for Enrico
    // only, the system prompt is enough, and the whole point of AndroidContactNameResolver is
    // that the app works fine — just with un-matched bridge names — if this is ever denied.
    // On a grant, warm the resolver's cache right away (off the sync loop's lock — see
    // MessaggiContainer.preloadContacts) instead of waiting for the first message that needs it.
    private val requestContactsPermission = registerForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) applicationContext.messaggiContainer.preloadContacts()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        if (checkSelfPermission(Manifest.permission.READ_CONTACTS) != PackageManager.PERMISSION_GRANTED) {
            requestContactsPermission.launch(Manifest.permission.READ_CONTACTS)
        } else {
            applicationContext.messaggiContainer.preloadContacts()
        }
        setContent {
            BrainAppTheme {
                Surface(color = MaterialTheme.colorScheme.background) {
                    MessaggiApp(applicationContext.messaggiContainer)
                }
            }
        }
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
