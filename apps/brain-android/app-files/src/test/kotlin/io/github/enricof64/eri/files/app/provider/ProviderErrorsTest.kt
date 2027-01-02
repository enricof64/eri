// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files.app.provider

import io.github.enricof64.eri.files.FilesError
import java.io.FileNotFoundException
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertTrue

class ProviderErrorsTest {
    private fun map(e: FilesError) = ProviderErrors.toException(e)

    @Test fun notFoundAndAMissingParentAreNotFound() {
        for (e in listOf(FilesError.NotFound("secret name.txt"), FilesError.ParentMissing())) assertEquals("not_found", assertIs<FileNotFoundException>(map(e)).message)
    }

    @Test fun networkProblemsAreNetwork() {
        for (e in listOf(FilesError.Unreachable(), FilesError.Timeout(), FilesError.Busy(), FilesError.Server(503))) assertEquals("network", assertIs<FileNotFoundException>(map(e)).message)
    }

    @Test fun accessIsNeverASecurityException() {
        assertEquals("forbidden", assertIs<FileNotFoundException>(map(FilesError.Forbidden())).message)
        assertEquals("unauthorized", assertIs<FileNotFoundException>(map(FilesError.Unauthorized())).message)
        assertTrue(listOf(FilesError.Forbidden(), FilesError.Unauthorized()).none { map(it) is SecurityException })
    }

    @Test fun nameProblemsAreIllegalArguments() {
        assertEquals("name_exists", assertIs<IllegalArgumentException>(map(FilesError.NameExists())).message)
        assertEquals("invalid_name", assertIs<IllegalArgumentException>(map(FilesError.InvalidName())).message)
    }

    @Test fun roomProblemsAreIllegalStatesWithTheCode() {
        assertEquals("quota", assertIs<IllegalStateException>(map(FilesError.Quota(1, 2, 3))).message)
        assertEquals("no_space", assertIs<IllegalStateException>(map(FilesError.NoSpace())).message)
        assertEquals("too_large", assertIs<IllegalStateException>(map(FilesError.TooLarge())).message)
    }

    @Test fun aChangedFileIsChanged() {
        for (e in listOf(FilesError.Stale(null), FilesError.ItemMismatch(null), FilesError.ExternalChange())) assertEquals("changed", assertIs<IllegalStateException>(map(e)).message)
    }

    @Test fun unsupportedThingsAreUnsupported() {
        assertIs<UnsupportedOperationException>(map(FilesError.Unsupported("copy")))
        assertIs<UnsupportedOperationException>(map(FilesError.CapabilityMissing(io.github.enricof64.eri.files.Capability.WRITE)))
    }

    @Test fun aFailedLocalCopyIsLocalCopy() = assertEquals("local_copy", assertIs<FileNotFoundException>(map(FilesError.LocalCopy("disk"))).message)

    @Test fun theServersTextAndNamesNeverReachTheMessage() {
        for (e in listOf(FilesError.NotFound("plan-private.txt"), FilesError.NameExists("plan-private.txt"), FilesError.Forbidden("plan-private.txt"), FilesError.Server(500, "plan-private.txt"), FilesError.Other("weird", 418, "plan-private.txt"))) {
            assertTrue(!map(e).message.orEmpty().contains("private"), e.code)
        }
    }

    @Test fun anythingElseBecomesAnIllegalStateOfItsCode() {
        assertEquals("weird", map(FilesError.Other("weird", 418, "x")).message)
        assertEquals("internal", assertIs<IllegalStateException>(ProviderErrors.map(ArithmeticException("path/to/secret"))).message)
        assertEquals("io", assertIs<FileNotFoundException>(ProviderErrors.map(java.io.IOException("/data/secret"))).message)
    }

    @Test fun listingProblemsPickTheRightText() {
        assertEquals(ProviderErrors.ListingProblem.NETWORK, ProviderErrors.listingProblem(FilesError.Unreachable()))
        assertEquals(ProviderErrors.ListingProblem.FORBIDDEN, ProviderErrors.listingProblem(FilesError.Forbidden()))
        assertEquals(ProviderErrors.ListingProblem.FORBIDDEN, ProviderErrors.listingProblem(FilesError.Unauthorized()))
        assertEquals(ProviderErrors.ListingProblem.GENERIC, ProviderErrors.listingProblem(FilesError.NotFound()))
    }
}
