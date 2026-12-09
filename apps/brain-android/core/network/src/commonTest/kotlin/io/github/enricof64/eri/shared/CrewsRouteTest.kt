// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.nav.BrainRoute
import kotlin.test.Test
import kotlin.test.assertEquals

// brain-assist SPEC §854: the push of a human gate opens the run in ERI Chat.
class CrewsRouteTest {
    @Test fun aRunLinkNamesTheCrewAndTheJob() {
        assertEquals(BrainRoute.Crews("cr_0123456789ab", "0123456789ab"), BrainRoute.parse("brain://crews/cr_0123456789ab/runs/0123456789ab"))
    }

    @Test fun anythingMalformedOpensThePageNotARun() {
        assertEquals(BrainRoute.Crews(), BrainRoute.parse("brain://crews"))
        for (bad in listOf("brain://crews/cr_0123456789ab", "brain://crews/cr_0123456789ab/runs/zz", "brain://crews/x/runs/0123456789ab",
            "brain://crews/cr_0123456789ab/jobs/0123456789ab", "brain://crews/cr_0123456789ab/runs/0123456789ab%2F..")) {
            assertEquals(BrainRoute.Crews(), BrainRoute.parse(bad), bad)       // an id that could change a path is never used
        }
    }
}
