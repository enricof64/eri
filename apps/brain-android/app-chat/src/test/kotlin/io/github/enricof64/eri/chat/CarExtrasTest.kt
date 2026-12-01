// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.car.CarInstallSource
import io.github.enricof64.eri.chat.car.CarInstallSource.Status
import io.github.enricof64.eri.chat.car.CarQuick
import kotlin.test.Test
import kotlin.test.assertEquals

/** SPEC §183: the car extras ported from ERI Brain (fictional data only). */
class CarExtrasTest {
    @Test fun whoStartedTheInstallDecides() {
        assertEquals(Status.PLAY, CarInstallSource.classify("com.android.vending", "com.android.vending"))
        // `pm install -i com.android.vending` from the shell: fake installer, shell initiator → hidden
        assertEquals(Status.NOT_PLAY, CarInstallSource.classify("com.android.shell", "com.android.vending"))
        assertEquals(Status.NOT_PLAY, CarInstallSource.classify("dev.imranr.obtainium", "dev.imranr.obtainium"))
    }

    @Test fun withoutTheInitiatorTheInstallerIsUsed() {
        assertEquals(Status.PLAY, CarInstallSource.classify(null, "com.android.vending"))
        assertEquals(Status.NOT_PLAY, CarInstallSource.classify("", "dev.imranr.obtainium"))
        assertEquals(Status.UNKNOWN, CarInstallSource.classify(null, null))
        assertEquals("dev.imranr.obtainium", CarInstallSource.Info(Status.NOT_PLAY, "", "dev.imranr.obtainium").origin)
    }

    @Test fun quickActionsRunOnThePhoneWithFixedArguments() {
        assertEquals("navigate", CarQuick.HOME.tool)
        assertEquals("casa", CarQuick.HOME.args["destination"]?.toString()?.trim('"'))
        assertEquals("media_control", CarQuick.MUSIC.tool)
        assertEquals("toggle", CarQuick.MUSIC.args["action"]?.toString()?.trim('"'))
        // «Leggi i messaggi» goes through the call (ERI reads them aloud), not a local tool
        assertEquals(null, CarQuick.MESSAGES.tool)
    }
}
