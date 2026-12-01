// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.ui

import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.tasks.TasksContainer
import io.github.enricof64.eri.tasks.data.TasksApi

/**
 * What the shared screens of :core:tasks (list dialogs, shared lists) take as "the server": the signed-in profile's API,
 * or an «offline» error when there is none, which they show in the dialog.
 */
val TasksContainer.screenApi: suspend () -> TasksApi
    get() = { api() ?: throw BrainApiException(0, "network", "offline") }
