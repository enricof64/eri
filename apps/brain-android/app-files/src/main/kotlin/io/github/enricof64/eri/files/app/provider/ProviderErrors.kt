// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files.app.provider

import io.github.enricof64.eri.files.FilesError
import io.github.enricof64.eri.files.Retry
import java.io.FileNotFoundException

/**
 * A failure as the exception the system expects from a documents provider. Messages carry the error CODE only (never the server's
 * text, a name or a path): the client app may show or log them. A SecurityException is deliberately never used: it ends the caller's flow.
 */
internal object ProviderErrors {
    /** What a listing says when it has nothing to show (the text is an Android string, chosen by the provider). */
    enum class ListingProblem { NETWORK, FORBIDDEN, GENERIC }

    fun listingProblem(e: FilesError): ListingProblem = when {
        e is FilesError.Forbidden || e is FilesError.Unauthorized -> ListingProblem.FORBIDDEN
        e.retry == Retry.LATER -> ListingProblem.NETWORK
        else -> ListingProblem.GENERIC
    }

    fun toException(e: FilesError): Exception = when (e) {
        is FilesError.NotFound, is FilesError.ParentMissing -> FileNotFoundException("not_found")
        is FilesError.Unreachable, is FilesError.Timeout, is FilesError.Busy, is FilesError.Server -> FileNotFoundException("network")
        is FilesError.Forbidden -> FileNotFoundException("forbidden")
        is FilesError.Unauthorized -> FileNotFoundException("unauthorized")
        is FilesError.NameExists, is FilesError.InvalidName -> IllegalArgumentException(e.code)
        is FilesError.Quota, is FilesError.NoSpace, is FilesError.TooLarge -> IllegalStateException(e.code)
        is FilesError.Stale, is FilesError.ItemMismatch, is FilesError.ExternalChange -> IllegalStateException("changed")
        is FilesError.CapabilityMissing, is FilesError.Unsupported -> UnsupportedOperationException(e.code)
        is FilesError.LocalCopy -> FileNotFoundException("local_copy")
        else -> IllegalStateException(e.code)
    }

    /** Anything thrown inside a call, as the exception to hand back: a [FilesError] by the table, the rest by its class only. */
    fun map(t: Throwable): Exception = when (t) {
        is FilesError -> toException(t)
        is FileNotFoundException, is IllegalArgumentException, is IllegalStateException, is UnsupportedOperationException -> t as Exception
        is kotlinx.coroutines.TimeoutCancellationException -> FileNotFoundException("network")
        is java.io.IOException -> FileNotFoundException("io")
        else -> IllegalStateException("internal")
    }

    /** The code of a failure for the log line. */
    fun codeOf(t: Throwable): String = (t as? FilesError)?.code ?: t.javaClass.simpleName
}
