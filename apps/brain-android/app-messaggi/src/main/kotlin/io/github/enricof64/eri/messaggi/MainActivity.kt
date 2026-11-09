package io.github.enricof64.eri.messaggi

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import io.github.enricof64.eri.messaggi.ui.MessaggiApp
import io.github.enricof64.eri.ui.theme.BrainAppTheme

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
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
