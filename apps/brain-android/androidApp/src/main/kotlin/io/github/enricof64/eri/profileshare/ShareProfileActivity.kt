// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.profileshare

import android.os.Bundle
import android.util.Log
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.ui.res.stringResource
import androidx.lifecycle.lifecycleScope
import io.github.enricof64.eri.R
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.ui.theme.BrainAppTheme
import io.github.enricof64.eri.ui.theme.BrainTheme
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.*

/**
 * Second Brain's side of "use the Second Brain profile" (see
 * core/onboarding/…/profileshare/ProfileShare.kt for the whole design).
 *
 * Reachable only by apps holding the `signature` permission (manifest), it
 * re-checks the caller's signature and asks the user before returning the
 * active profile's server + token as the activity result.
 */
class ShareProfileActivity : ComponentActivity() {

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setResult(RESULT_CANCELED)
        // A confirmation dialog must not be clickable through an overlay (tapjacking).
        window.decorView.filterTouchesWhenObscured = true

        val caller = callingPackage
        val active = container.profiles.state.value.active
        val decision = ProfileSharePolicy.decide(
            callerPackage = caller,
            ownPackage = packageName,
            sameSignature = caller != null && ProfileSharePlatform.sameSignature(this, caller),
            hasProfile = active != null,
        )
        if (decision !is ShareDecision.AskUser || active == null) {
            val reason = (decision as? ShareDecision.Refuse)?.reason
            Log.w(TAG, "profile share refused: $reason (caller=$caller)")
            if (reason == RefuseReason.NO_PROFILE) {
                Toast.makeText(this, R.string.profile_share_no_profile, Toast.LENGTH_LONG).show()
            }
            finish()
            return
        }
        val callerLabel = ProfileSharePlatform.appLabel(this, decision.callerPackage)

        setContent {
            BrainAppTheme(systemBars = false) {
                AlertDialog(
                    onDismissRequest = { finish() },
                    title = { Text(stringResource(Res.string.profile_share_title)) },
                    text = {
                        Text(stringResource(Res.string.profile_share_body, callerLabel, decision.callerPackage, active.name, active.serverUrl))
                    },
                    confirmButton = {
                        TextButton(onClick = { share(active) }) { Text(stringResource(Res.string.profile_share_allow)) }
                    },
                    dismissButton = {
                        TextButton(onClick = { finish() }) { Text(stringResource(Res.string.profile_share_deny)) }
                    },
                )
            }
        }
    }

    private fun share(profile: Profile) {
        lifecycleScope.launch {
            val token = container.profiles.token(profile.id)
            if (token != null) {
                val data = android.content.Intent()
                ProfileSharePolicy.resultExtras(profile.serverUrl, token, profile.name).forEach { (k, v) -> data.putExtra(k, v) }
                setResult(RESULT_OK, data)
            }
            finish()
        }
    }

    private companion object {
        const val TAG = "BrainProfileShare"
    }
}
