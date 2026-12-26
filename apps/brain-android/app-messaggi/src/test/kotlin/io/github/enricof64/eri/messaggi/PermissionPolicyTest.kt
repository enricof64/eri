// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi

import android.Manifest
import io.github.enricof64.eri.messaggi.ui.PermissionPolicy
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** No chain of prompts at first launch: each permission is explained once, where it is first needed. */
class PermissionPolicyTest {
    private val all = listOf(Manifest.permission.READ_CONTACTS, Manifest.permission.READ_PHONE_STATE, Manifest.permission.POST_NOTIFICATIONS)

    @Test fun notificationsOnlyExistFromAndroid13() {
        assertFalse(PermissionPolicy.applies(Manifest.permission.POST_NOTIFICATIONS, 32))
        assertTrue(PermissionPolicy.applies(Manifest.permission.POST_NOTIFICATIONS, 33))
        assertTrue(PermissionPolicy.applies(Manifest.permission.READ_CONTACTS, 29))
    }

    @Test fun theFirstOneNotGrantedAndNotAskedComesFirst() =
        assertEquals(Manifest.permission.READ_CONTACTS, PermissionPolicy.nextToAsk(all, 33, { false }, { false }))

    @Test fun grantedOrAskedBeforeIsSkippedSoARefusalIsRespected() {
        val granted = setOf(Manifest.permission.READ_CONTACTS)
        val asked = setOf(Manifest.permission.READ_PHONE_STATE)
        assertEquals(Manifest.permission.POST_NOTIFICATIONS, PermissionPolicy.nextToAsk(all, 33, { it in granted }, { it in asked }))
        assertNull(PermissionPolicy.nextToAsk(all, 33, { it in granted }, { true }))
    }

    @Test fun onlyWhatTheFeatureNeedsIsAsked() =
        assertEquals(Manifest.permission.READ_PHONE_STATE, PermissionPolicy.nextToAsk(listOf(Manifest.permission.READ_PHONE_STATE), 33, { false }, { false }))

    @Test fun notificationsAreNeverAskedBelowAndroid13() =
        assertNull(PermissionPolicy.nextToAsk(listOf(Manifest.permission.POST_NOTIFICATIONS), 31, { false }, { false }))
}
