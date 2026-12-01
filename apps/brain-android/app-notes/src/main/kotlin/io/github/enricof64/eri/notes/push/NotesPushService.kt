// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.push

import io.github.enricof64.eri.core.push.AppPushService
import io.github.enricof64.eri.core.push.PushController
import io.github.enricof64.eri.notes.notesContainer
import io.github.enricof64.eri.notes.widget.NotesWidget
import io.github.enricof64.eri.shared.push.PushMessage
import kotlinx.coroutines.launch

/** ERI Note's UnifiedPush receiver (the plumbing is in [AppPushService]). */
class NotesPushService : AppPushService() {
    override val push: PushController get() = NotesPushManager
    override val logTag = "NotesPush"

    override fun onPush(msg: PushMessage, instance: String) {
        val ctx = applicationContext
        if (NotesPushAction.of(msg.type) == NotesPushAction.NOTIFY) {
            NotesNotifier.show(ctx, msg, instance, NotesPushManager.profileName(ctx, instance))
        }
        // what changed elsewhere: pull it now (the widget redraws after the sync)
        ctx.notesContainer.activeSync()?.requestSoon()
        ctx.notesContainer.scope.launch { NotesWidget.refresh(ctx) }
    }
}
