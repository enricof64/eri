// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.account

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalUriHandler
import io.github.enricof64.eri.ui.components.LegalLinks
import io.github.enricof64.eri.core.onboarding.generated.resources.Res
import io.github.enricof64.eri.core.onboarding.generated.resources.legal_privacy_policy
import io.github.enricof64.eri.core.onboarding.generated.resources.legal_support
import org.jetbrains.compose.resources.stringResource

/** «Privacy policy» and «Support», each opening the browser. Shown on the first screen and in the account/about page of every iOS app. */
@Composable
fun LegalLinksRow(modifier: Modifier = Modifier) {
    val uri = LocalUriHandler.current
    Row(modifier.fillMaxWidth(), horizontalArrangement = Arrangement.Center) {
        TextButton(onClick = { runCatching { uri.openUri(LegalLinks.PRIVACY_POLICY_URL) } }) { Text(stringResource(Res.string.legal_privacy_policy)) }
        TextButton(onClick = { runCatching { uri.openUri(LegalLinks.SUPPORT_URL) } }) { Text(stringResource(Res.string.legal_support)) }
    }
}
