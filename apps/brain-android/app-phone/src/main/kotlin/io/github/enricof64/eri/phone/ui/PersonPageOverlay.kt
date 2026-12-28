// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.ui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Modifier
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.ui.platform.LocalContext
import io.github.enricof64.eri.phone.PhoneContainer
import io.github.enricof64.eri.phone.data.NickPrefs
import io.github.enricof64.eri.phone.people.PersonPageController
import io.github.enricof64.eri.phone.people.PersonPageScreen
import io.github.enricof64.eri.phone.people.SecretPersonPageCache
import io.github.enricof64.eri.security.KeystoreSecretStorage
import io.github.enricof64.eri.shared.net.LazyPeopleTransport
import kotlinx.datetime.TimeZone
import kotlinx.datetime.todayIn
import kotlin.time.Clock

/**
 * The person page (common code, `:core:phone`) over ERI Phone. The names and numbers stay in the phone's contacts: [onEdit] opens ERI
 * Phone's own contact editor (which writes the phone's address book), or is null for a number that is not a saved contact.
 * While the phone is locked nothing private is loaded ([rememberUnlocked] fails closed).
 */
@Composable
internal fun PersonPageOverlay(
    personId: Long,
    app: PhoneContainer,
    onEdit: (() -> Unit)?,
    onOpenPerson: (Long) -> Unit,
    onClose: () -> Unit,
) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val unlocked = rememberUnlocked()
    val profileState by app.profiles.state.collectAsStateWithLifecycle()
    val profileId = profileState.active?.id
    val controller = remember(personId, profileId) {
        PersonPageController(
            personId, LazyPeopleTransport { app.sections.people() }, scope,
            today = { Clock.System.todayIn(TimeZone.currentSystemDefault()).toString() },
            year = { Clock.System.todayIn(TimeZone.currentSystemDefault()).year },
            now = { System.currentTimeMillis() },
            lang = { java.util.Locale.getDefault().language },
            cache = SecretPersonPageCache(KeystoreSecretStorage(ctx.applicationContext), profileId, System::currentTimeMillis),
        )
    }
    val nickFirst = remember { NickPrefs(ctx).nicknameFirst }
    PersonPageScreen(
        controller, unlocked = unlocked, nicknameFirst = nickFirst, onBack = onClose,
        onEditContact = onEdit, onOpenPerson = onOpenPerson, modifier = Modifier.fillMaxSize().statusBarsPadding(),
    )
}
