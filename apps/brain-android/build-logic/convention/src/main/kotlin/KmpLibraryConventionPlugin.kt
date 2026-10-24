import com.android.build.api.dsl.LibraryExtension
import org.gradle.api.Plugin
import org.gradle.api.Project
import org.jetbrains.kotlin.gradle.dsl.KotlinMultiplatformExtension

/**
 * Kotlin Multiplatform library: `brain.kmp.library`.
 *
 * Only the Android target is enabled today. commonMain must never import
 * android.* or java.* (PureCommonMainTest checks it in every module): that is
 * what lets iOS be added later without rewrites.
 *
 * For iOS: add `iosArm64()` and `iosSimulatorArm64()` here, then in the modules
 * `iosMain.dependencies { implementation(libs.ktor.client.darwin) }` plus the
 * `actual`s of what lives in androidMain today (HTTP engine, Keychain storage).
 */
class KmpLibraryConventionPlugin : Plugin<Project> {
    override fun apply(target: Project) = with(target) {
        pluginManager.apply("org.jetbrains.kotlin.multiplatform")
        pluginManager.apply("com.android.library")
        extensions.configure(KotlinMultiplatformExtension::class.java) {
            androidTarget {
                compilerOptions { jvmTarget.set(BrainBuild.JVM_TARGET) }
            }
        }
        extensions.configure(LibraryExtension::class.java) {
            configureAndroidCommon(this)
            defaultConfig.consumerProguardFiles("consumer-rules.pro")
        }
    }
}
