// SPDX-License-Identifier: MPL-2.0
import com.android.build.api.dsl.ApplicationExtension
import org.gradle.api.GradleException
import org.gradle.api.Plugin
import org.gradle.api.Project

/**
 * Android app: `brain.android.application`. Every app (Second Brain, ERI Chat,
 * Notes later) shares versioning, signing and build types from here; an app
 * only sets its `namespace`, `applicationId` and dependencies.
 */
class AndroidApplicationConventionPlugin : Plugin<Project> {
    override fun apply(target: Project) = with(target) {
        pluginManager.apply("com.android.application")
        pluginManager.apply("org.jetbrains.kotlin.android")
        extensions.configure(ApplicationExtension::class.java) {
            configureAndroidCommon(this)
            defaultConfig.targetSdk = BrainBuild.TARGET_SDK

            // Version from CI (.github/workflows/_android-app.yml):
            // versionCode = `git rev-list --count HEAD` of the built commit,
            // versionName = "0.1.<versionCode>". Android (and Obtainium) only
            // upgrade when versionCode goes UP. Locally, without either, it
            // stays 1 / "0.1.0".
            defaultConfig.versionCode = setting("brain.versionCode", "BRAIN_VERSION_CODE")?.toIntOrNull() ?: 1
            defaultConfig.versionName = setting("brain.versionName", "BRAIN_VERSION_NAME") ?: "0.1.0"

            // ONE signing key for every app: same key = installed apps upgrade
            // in place (a different key means INSTALL_FAILED_UPDATE_INCOMPATIBLE)
            // and = the apps can share the profile through the `signature`
            // permission (core/onboarding/…/ProfileShare.kt).
            //
            // Where the key comes from, in order:
            //  1. BRAIN_KEYSTORE_PATH (+ BRAIN_KEYSTORE_PASSWORD, BRAIN_KEY_ALIAS,
            //     BRAIN_KEY_PASSWORD), or the same as -Pbrain.keystore.* — CI
            //     decodes it from a repository secret;
            //  2. neither: AGP's per-machine debug key (~/.android/debug.keystore,
            //     generated on first build, never shared). Such APKs cannot upgrade
            //     the published ones, by design.
            // There is NO committed keystore (a test fails if one comes back).
            val explicitPath = setting("brain.keystore.path", "BRAIN_KEYSTORE_PATH")
            val storeFile = when {
                explicitPath != null -> file(explicitPath).also {
                    if (!it.isFile) throw GradleException("BRAIN_KEYSTORE_PATH=$explicitPath does not exist")
                }
                else -> null
            }
            if (storeFile != null) {
                signingConfigs.getByName("debug") {
                    this.storeFile = storeFile
                    storePassword = setting("brain.keystore.password", "BRAIN_KEYSTORE_PASSWORD") ?: "android"
                    keyAlias = setting("brain.key.alias", "BRAIN_KEY_ALIAS") ?: "androiddebugkey"
                    keyPassword = setting("brain.key.password", "BRAIN_KEY_PASSWORD") ?: "android"
                }
            } else {
                logger.warn("brain: no shared keystore, signing with the local debug key (APK will not upgrade published ones)")
            }

            // RELEASE key: a separate key, never the debug one above (that one's
            // file has been public). Release apps have their own applicationId
            // (no `.debug`) and their own signature permissions, so they install
            // next to the debug apps and never have to upgrade them. Same rule
            // as debug: ONE release key for every app, never rotated once an APK
            // signed with it is out. Only from outside the repo:
            // BRAIN_RELEASE_KEYSTORE_PATH + BRAIN_RELEASE_KEYSTORE_PASSWORD +
            // BRAIN_RELEASE_KEY_ALIAS (+ BRAIN_RELEASE_KEY_PASSWORD, default the
            // store password), or the same as -Pbrain.release.*.
            // Without them the release APK stays UNSIGNED (the CI check today).
            // -Pbrain.release.signWithDebugKey=true signs it with the debug key
            // instead: to install an R8 build on a test phone, never to publish.
            val releasePath = setting("brain.release.keystore.path", "BRAIN_RELEASE_KEYSTORE_PATH")
            val releaseSigning = when {
                releasePath != null -> signingConfigs.create("release") {
                    fun required(property: String, env: String) = setting(property, env)
                        ?: throw GradleException("BRAIN_RELEASE_KEYSTORE_PATH is set but $env is missing")
                    this.storeFile = file(releasePath).also {
                        if (!it.isFile) throw GradleException("BRAIN_RELEASE_KEYSTORE_PATH=$releasePath does not exist")
                    }
                    storePassword = required("brain.release.keystore.password", "BRAIN_RELEASE_KEYSTORE_PASSWORD")
                    keyAlias = required("brain.release.key.alias", "BRAIN_RELEASE_KEY_ALIAS")
                    keyPassword = setting("brain.release.key.password", "BRAIN_RELEASE_KEY_PASSWORD") ?: storePassword
                }
                setting("brain.release.signWithDebugKey", "BRAIN_RELEASE_SIGN_WITH_DEBUG_KEY") == "true" -> {
                    logger.warn("brain: release signed with the DEBUG key, for testing only: do not publish it")
                    signingConfigs.getByName("debug")
                }
                else -> null
            }

            // No Google-encrypted dependency report inside the APK: F-Droid
            // rejects it and nobody else can read it. The AAB (Play) keeps it.
            dependenciesInfo.includeInApk = false

            buildTypes.getByName("debug") {
                signingConfig = signingConfigs.getByName("debug")
                manifestPlaceholders["brainSharePermission"] = BrainBuild.sharePermission(debug = true)
                manifestPlaceholders["brainLocalBrainPermission"] = BrainBuild.localBrainPermission(debug = true)
                // Debug builds are never shipped: the service that
                // answers over the brain cache is off in debug builds unless asked for.
                manifestPlaceholders["brainLocalBrainEnabled"] =
                    (setting("brain.debug.localBrain", "BRAIN_DEBUG_LOCAL_BRAIN") == "true").toString()
                // The debug APK installs NEXT TO a future release.
                applicationIdSuffix = ".debug"
                versionNameSuffix = "-debug"
            }
            buildTypes.getByName("release") {
                manifestPlaceholders["brainSharePermission"] = BrainBuild.sharePermission(debug = false)
                manifestPlaceholders["brainLocalBrainPermission"] = BrainBuild.localBrainPermission(debug = false)
                manifestPlaceholders["brainLocalBrainEnabled"] = "true"
                // R8: shrink + obfuscate code, drop unused resources. Rules live
                // in each app's proguard-rules.pro and in the libraries'
                // consumer-rules.pro. Signing: see releaseSigning above; the
                // release workflow (android-release.yml) signs and publishes it.
                signingConfig = releaseSigning
                isMinifyEnabled = true
                isShrinkResources = true
                proguardFiles(
                    getDefaultProguardFile("proguard-android-optimize.txt"),
                    "proguard-rules.pro",
                    // v/d/i logging is removed from release builds (shared rule file at the project root)
                    target.rootProject.file("gradle/release-log-strip.pro").path,
                )
            }

            buildFeatures.buildConfig = true
            // AGP 9 turned resValue() off by default; the apps use it for their names.
            buildFeatures.resValues = true
        }
        configureKotlinAndroid()
    }
}
