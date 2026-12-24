// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files.app

import io.github.enricof64.eri.shared.profile.Profile
import kotlin.test.Test
import kotlin.test.assertEquals

/** "No profile" never lands in the demo: the demo is only what a person chose. */
class FilesStartTest {
    private val ok = Profile(id = "a", name = "Enrico", serverUrl = "https://assist.example.test")
    private val blank = Profile(id = "b", name = "Empty", serverUrl = "")

    @Test fun firstRunWithNoProfileIsTheSignInScreen() = assertEquals(Start.SIGN_IN, FilesStart.route(false, false, null))
    @Test fun demoIsOnlyWhatWasChosen() = assertEquals(Start.DEMO, FilesStart.route(false, true, null))
    @Test fun leavingTheDemoWithNoProfileGoesBackToSignIn() = assertEquals(Start.SIGN_IN, FilesStart.route(false, false, null))
    @Test fun aProfileWithoutAFilesServerGetsTheConnectScreenNotTheDemo() = assertEquals(Start.CONNECT, FilesStart.route(false, false, blank))
    @Test fun aWorkingProfileShowsTheFiles() = assertEquals(Start.FILES, FilesStart.route(false, false, ok))
    @Test fun aShareWinsOverEverything() = assertEquals(Start.SEND, FilesStart.route(true, true, ok))
}
