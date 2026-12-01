// SPDX-License-Identifier: AGPL-3.0-only
import com.android.build.api.dsl.ApplicationExtension
import com.android.build.api.dsl.LibraryExtension
import org.gradle.api.JavaVersion
import org.gradle.api.Project
import org.jetbrains.kotlin.gradle.dsl.JvmTarget
import org.jetbrains.kotlin.gradle.dsl.KotlinAndroidProjectExtension

/**
 * Values shared by every Android/KMP module. Changing them here changes them
 * for all apps at once, so minSdk and targetSdk stay consistent by construction.
 */
object BrainBuild {
    const val COMPILE_SDK = 36
    const val MIN_SDK = 31
    const val TARGET_SDK = 36
    val JAVA = JavaVersion.VERSION_17
    val JVM_TARGET = JvmTarget.JVM_17

    /** Prefix of the app family's ids and packages (since #384; keep it stable: upgrades). */
    const val FAMILY_ID = "io.github.enricof64.eri"

    /**
     * The `signature` permission that guards profile sharing. One per build
     * type: debug apps (debug key) and release apps (release key) must not
     * define the SAME permission, or the second one would refuse to install
     * (INSTALL_FAILED_DUPLICATE_PERMISSION).
     */
    fun sharePermission(debug: Boolean): String =
        if (debug) "$FAMILY_ID.debug.permission.SHARE_PROFILE" else "$FAMILY_ID.permission.SHARE_PROFILE"

    /**
     * The `signature` permission that guards the local brain (on-device model +
     * brain cache) Second Brain lends to the family's apps. One per build type,
     * for the same reason as [sharePermission].
     */
    fun localBrainPermission(debug: Boolean): String =
        if (debug) "$FAMILY_ID.debug.permission.LOCAL_BRAIN" else "$FAMILY_ID.permission.LOCAL_BRAIN"
}

// AGP 9: CommonExtension has no type parameters and no setters any more, so
// one overload per extension type (same four lines).
internal fun Project.configureAndroidCommon(ext: ApplicationExtension) {
    ext.compileSdk = BrainBuild.COMPILE_SDK
    ext.defaultConfig.minSdk = BrainBuild.MIN_SDK
    ext.compileOptions.sourceCompatibility = BrainBuild.JAVA
    ext.compileOptions.targetCompatibility = BrainBuild.JAVA
}

internal fun Project.configureAndroidCommon(ext: LibraryExtension) {
    ext.compileSdk = BrainBuild.COMPILE_SDK
    ext.defaultConfig.minSdk = BrainBuild.MIN_SDK
    ext.compileOptions.sourceCompatibility = BrainBuild.JAVA
    ext.compileOptions.targetCompatibility = BrainBuild.JAVA
}

internal fun Project.configureKotlinAndroid() {
    extensions.configure(KotlinAndroidProjectExtension::class.java) {
        compilerOptions.jvmTarget.set(BrainBuild.JVM_TARGET)
    }
}

/** Gradle property first (`-Pbrain.x=…`), then environment variable, else null. */
internal fun Project.setting(property: String, env: String): String? =
    providers.gradleProperty(property).orNull?.takeIf { it.isNotBlank() }
        ?: System.getenv(env)?.takeIf { it.isNotBlank() }
