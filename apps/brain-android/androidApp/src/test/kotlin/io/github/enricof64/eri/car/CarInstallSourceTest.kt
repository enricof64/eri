package io.github.enricof64.eri.car

import io.github.enricof64.eri.car.CarInstallSource.Status
import kotlin.test.Test
import kotlin.test.assertEquals

class CarInstallSourceTest {
    @Test fun whoStartedTheInstallDecides() {
        assertEquals(Status.PLAY, CarInstallSource.classify("com.android.vending", "com.android.vending"))
        // `pm install -i com.android.vending` dalla shell: installer finto, avvio della shell → Android Auto la nasconde.
        assertEquals(Status.NOT_PLAY, CarInstallSource.classify("com.android.shell", "com.android.vending"))
        assertEquals(Status.NOT_PLAY, CarInstallSource.classify("dev.imranr.obtainium", "dev.imranr.obtainium"))
    }

    @Test fun withoutTheInitiatorTheInstallerIsUsed() {
        assertEquals(Status.PLAY, CarInstallSource.classify(null, "com.android.vending"))
        assertEquals(Status.NOT_PLAY, CarInstallSource.classify("", "dev.imranr.obtainium"))
        assertEquals(Status.UNKNOWN, CarInstallSource.classify(null, null))
    }
}
