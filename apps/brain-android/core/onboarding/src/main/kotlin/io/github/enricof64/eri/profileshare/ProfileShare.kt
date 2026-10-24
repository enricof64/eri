package io.github.enricof64.eri.profileshare

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import androidx.activity.result.contract.ActivityResultContract
import io.github.enricof64.eri.shared.profile.InviteParse
import io.github.enricof64.eri.shared.profile.ProfileInvite
import io.github.enricof64.eri.shared.profile.ProfileInvites

/**
 * "Use the Second Brain profile": another app of the family (ERI Chat, Notes…)
 * gets the active profile (server + token) from Second Brain without the user
 * pasting the token again.
 *
 * How it stays safe, layer by layer:
 * 1. Explicit intent to Second Brain's package, answered by an Activity that
 *    is exported ONLY behind a `signature` permission (`${brainSharePermission}`
 *    in the manifests, named by build-logic): only apps signed with the same
 *    key can even start it.
 * 2. The token travels back as an activity RESULT, which Android delivers to
 *    the caller only — no broadcast, no ContentProvider readable later.
 * 3. Second Brain checks again: the caller must be known ([Activity.getCallingPackage],
 *    set only by startActivityForResult) and have the same signature.
 * 4. The user confirms every share in a dialog that names the calling app.
 *    This is what still protects the token while the signing key is a
 *    debug key whose file is (or was) public: anyone could sign an APK with
 *    it, but nobody can tap "Allow" for the user.
 * The receiving app then verifies the token with `GET /v1/me` and stores its
 * own encrypted copy (Keystore of ITS package), like a typed one.
 */
object ProfileShareContract {
    const val ACTION = "io.github.enricof64.eri.action.SHARE_PROFILE"
    const val EXTRA_SERVER = "io.github.enricof64.eri.extra.SERVER"
    const val EXTRA_TOKEN = "io.github.enricof64.eri.extra.TOKEN"
    const val EXTRA_NAME = "io.github.enricof64.eri.extra.PROFILE_NAME"
}

/** What the sharing side does with a request. */
sealed interface ShareDecision {
    data class AskUser(val callerPackage: String) : ShareDecision
    data class Refuse(val reason: RefuseReason) : ShareDecision
}

enum class RefuseReason { UNKNOWN_CALLER, SELF, FOREIGN_SIGNATURE, NO_PROFILE }

/** The sharing rule, pure so that it is unit-tested. */
object ProfileSharePolicy {
    fun decide(callerPackage: String?, ownPackage: String, sameSignature: Boolean, hasProfile: Boolean): ShareDecision = when {
        // Without startActivityForResult nobody would receive the result, and we could not know who asks.
        callerPackage.isNullOrBlank() -> ShareDecision.Refuse(RefuseReason.UNKNOWN_CALLER)
        callerPackage == ownPackage -> ShareDecision.Refuse(RefuseReason.SELF)
        !sameSignature -> ShareDecision.Refuse(RefuseReason.FOREIGN_SIGNATURE)
        !hasProfile -> ShareDecision.Refuse(RefuseReason.NO_PROFILE)
        else -> ShareDecision.AskUser(callerPackage)
    }

    /** The answer's extras: exactly what an invite carries, nothing else. */
    fun resultExtras(server: String, token: String, name: String?): Map<String, String> = buildMap {
        put(ProfileShareContract.EXTRA_SERVER, server)
        put(ProfileShareContract.EXTRA_TOKEN, token)
        name?.let { put(ProfileShareContract.EXTRA_NAME, it) }
    }

    /** Reads an answer with the same validation as a QR invite; null if missing or invalid. */
    fun parseResult(extra: (String) -> String?): ProfileInvite? {
        val server = extra(ProfileShareContract.EXTRA_SERVER) ?: return null
        val token = extra(ProfileShareContract.EXTRA_TOKEN) ?: return null
        val uri = ProfileInvites.toUri(ProfileInvite(server, token, extra(ProfileShareContract.EXTRA_NAME)))
        // Shared by Second Brain, not scanned: not a deprecated QR.
        return (ProfileInvites.parse(uri) as? InviteParse.Ok)?.invite?.takeIf { it.pairingCode == null }?.copy(legacyQr = false)
    }
}

/** Requesting side: `registerForActivityResult(ImportSharedProfile(pkg))`. */
class ImportSharedProfile(private val sharingPackage: String) : ActivityResultContract<Unit, ProfileInvite?>() {
    override fun createIntent(context: Context, input: Unit): Intent =
        Intent(ProfileShareContract.ACTION).setPackage(sharingPackage)

    override fun parseResult(resultCode: Int, intent: Intent?): ProfileInvite? {
        if (resultCode != Activity.RESULT_OK || intent == null) return null
        return ProfileSharePolicy.parseResult { intent.getStringExtra(it) }
    }
}

object ProfileSharePlatform {
    /** True if [packageName] is installed and answers the share action (needs a `<queries>` entry). */
    fun canShare(context: Context, packageName: String): Boolean {
        val intent = Intent(ProfileShareContract.ACTION).setPackage(packageName)
        val pm = context.packageManager
        // The flags overload exists only from API 33; minSdk is 31.
        val found = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            pm.queryIntentActivities(intent, PackageManager.ResolveInfoFlags.of(0))
        } else {
            @Suppress("DEPRECATION") pm.queryIntentActivities(intent, 0)
        }
        return found.isNotEmpty()
    }

    fun sameSignature(context: Context, otherPackage: String): Boolean =
        context.packageManager.checkSignatures(context.packageName, otherPackage) == PackageManager.SIGNATURE_MATCH

    /** The caller's user-visible name, for the confirmation dialog (falls back to the package). */
    fun appLabel(context: Context, packageName: String): String = runCatching {
        val pm = context.packageManager
        val info = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            pm.getApplicationInfo(packageName, PackageManager.ApplicationInfoFlags.of(0))
        } else {
            @Suppress("DEPRECATION") pm.getApplicationInfo(packageName, 0)
        }
        pm.getApplicationLabel(info).toString()
    }.getOrDefault(packageName)
}
