// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.theme

import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.CubicBezierEasing
import androidx.compose.animation.core.FiniteAnimationSpec
import androidx.compose.animation.core.spring
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.ColorScheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Shapes
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.ReadOnlyComposable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.compositeOver
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.Font
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.sp

// ── Design system v1 (redesign-handoff/DESIGN.md) ──────────────────────────
// Monochrome UI: ink on paper. Colour only comes from ERI's orb and from data
// (charts, rings, calendars, status dots). Two themes, light and dark.

/**
 * The static palette. Accents are the DARK-theme values (the orb's own
 * palette, also used by legacy screens and by overlays that are always dark);
 * theme-aware code reads [BrainTheme.colors] instead.
 */
object BrainColors {
    val Ink = Color(0xFF0C0D0F)
    val Surface1 = Color(0xFF131417)
    val Surface2 = Color(0xFF1B1C20)
    val Surface3 = Color(0xFF26272C)
    val Surface4 = Color(0xFF303137)
    val Outline = Color(0xFF3A3B41)
    val OutlineSoft = Color(0xFF222327)

    val Amber = Color(0xFFF4B860)
    val AmberDeep = Color(0xFF3A2606)
    val AmberContainer = Color(0xFF4A3412)
    val Aqua = Color(0xFF7FD6C8)
    val AquaContainer = Color(0xFF113A35)
    val Lilac = Color(0xFFB3A6FF)
    val LilacContainer = Color(0xFF2B2550)
    val Rose = Color(0xFFFF8A80)
    val RoseContainer = Color(0xFF4A1D1A)

    val TextHigh = Color(0xFFEEEEF0)
    val TextMid = Color(0xFFA4A6AD)
    val TextLow = Color(0xFF6E7078)
}

/** The tokens of one theme (DESIGN.md «Color tokens»). */
@Immutable
data class BrainPalette(
    val isDark: Boolean,
    /** Screen background. */
    val bg: Color,
    /** Card. */
    val s1: Color,
    /** Search field, segmented track, icon tile. */
    val s2: Color,
    /** Ring track, secondary selection. */
    val s3: Color,
    /** Card border, divider. */
    val line: Color,
    /** Outline button / chip border. */
    val line2: Color,
    /** Primary text, active state. */
    val t1: Color,
    /** Secondary text, icons. */
    val t2: Color,
    /** Meta, labels, inactive nav. */
    val t3: Color,
    /** Glass surfaces (nav bar, chips over the halo): bg at 86–88 %. */
    val glass: Color,
    // accents: orb + data, and text only to express a state (selected, unread, error, positive), never as decoration or on buttons.
    // Official exception: an accent used as text must reach 4.5:1 on the surface under it (TokenContrastTest guards the pairs).
    val amber: Color,
    val lilac: Color,
    val aqua: Color,
    val rose: Color,
    // legacy tinted containers (pre-redesign screens: chips, banners); theme-aware
    val amberContainer: Color,
    val aquaContainer: Color,
    val lilacContainer: Color,
    val roseContainer: Color,
    /** Deep amber background (approval / warning cards). */
    val amberDeep: Color,
    /** App token (ERI Messaggi redesign-handoff/DESIGN.md §1): WhatsApp's badge fill.
     * Buttons and text never use it — only the app badge on an avatar. */
    val wa: Color,
    /** App token (DESIGN.md §1): SMS/RCS's badge fill. Same rule as [wa]. */
    val sms: Color,
    /** App token: Instagram's badge fill (SPEC §720). Same rule as [wa]. */
    val ig: Color = Color(0xFFC4306F),
) {
    /** Data mapping (DESIGN.md): Family = aqua, Work = lilac, Personal = amber. */
    val family: Color get() = aqua
    val work: Color get() = lilac
    val personal: Color get() = amber
}

val DarkPalette = BrainPalette(
    isDark = true,
    bg = Color(0xFF0C0D0F), s1 = Color(0xFF131417), s2 = Color(0xFF1B1C20), s3 = Color(0xFF26272C),
    line = Color.White.copy(alpha = 0.06f), line2 = Color.White.copy(alpha = 0.12f),
    t1 = Color(0xFFEEEEF0), t2 = Color(0xFFA4A6AD), t3 = Color(0xFF8D8F98),
    glass = Color(0xFF0C0D0F).copy(alpha = 0.86f),
    amber = Color(0xFFF4B860), lilac = Color(0xFFB3A6FF), aqua = Color(0xFF7FD6C8), rose = Color(0xFFFF8A80),
    amberContainer = BrainColors.AmberContainer, aquaContainer = BrainColors.AquaContainer,
    lilacContainer = BrainColors.LilacContainer, roseContainer = BrainColors.RoseContainer, amberDeep = BrainColors.AmberDeep,
    wa = Color(0xFF3DDC84), sms = Color(0xFF8AB4F8), ig = Color(0xFFFF6FA5),
)

private val InkLight = Color(0xFF111214)

val LightPalette = BrainPalette(
    isDark = false,
    bg = Color(0xFFF7F7F5), s1 = Color(0xFFFFFFFF), s2 = Color(0xFFF0F0ED), s3 = Color(0xFFE4E4E0),
    line = InkLight.copy(alpha = 0.07f), line2 = InkLight.copy(alpha = 0.14f),
    t1 = Color(0xFF141518), t2 = Color(0xFF575A62), t3 = Color(0xFF666871),
    glass = Color(0xFFF7F7F5).copy(alpha = 0.88f),
    // darker accents: AA 4.5:1 as text on bg/s1/s2 and on their own 20 % tint (TokenContrastTest)
    amber = Color(0xFF79500C), lilac = Color(0xFF513DCE), aqua = Color(0xFF176358), rose = Color(0xFF9E3028),
    amberContainer = Color(0xFFF5E6CC), aquaContainer = Color(0xFFD6EEEA),
    lilacContainer = Color(0xFFE6E2FA), roseContainer = Color(0xFFF9E0DD), amberDeep = Color(0xFFFBF1DF),
    wa = Color(0xFF1FA855), sms = Color(0xFF3B6FD8), ig = Color(0xFFC4306F),
)

/** The user's choice (Settings): follow the system, or force one theme. */
enum class ThemeMode { SYSTEM, LIGHT, DARK }

/** Which accent tints the orb's plasma (ORB.md «time-of-day bias»). */
enum class OrbAccent { AMBER, LILAC, AQUA }

/**
 * Time of day (Oggi greeting + halo, orb bias): morning amber→aqua,
 * afternoon aqua→amber, evening amber→lilac, night lilac→aqua.
 */
enum class TimeOfDay(val greeting: String, val bias: OrbAccent) {
    MATTINA("Buongiorno", OrbAccent.AMBER),
    POMERIGGIO("Buon pomeriggio", OrbAccent.AQUA),
    SERA("Buonasera", OrbAccent.AMBER),
    NOTTE("Buonanotte", OrbAccent.LILAC);

    /** The two halo / gradient colours for [p]. */
    fun colors(p: BrainPalette): Pair<Color, Color> = when (this) {
        MATTINA -> p.amber to p.aqua
        POMERIGGIO -> p.aqua to p.amber
        SERA -> p.amber to p.lilac
        NOTTE -> p.lilac to p.aqua
    }

    companion object {
        /** Same cut-offs as the prototype: <5 night, <12 morning, <18 afternoon, <22 evening. */
        fun fromHour(hour: Int): TimeOfDay = when {
            hour < 5 -> NOTTE
            hour < 12 -> MATTINA
            hour < 18 -> POMERIGGIO
            hour < 22 -> SERA
            else -> NOTTE
        }

        fun now(): TimeOfDay = fromHour(currentHourOfDay())
    }
}

/** Material's scheme from the tokens: monochrome, primary = t1 (filled = t1 bg + bg text). */
fun BrainPalette.toColorScheme(): ColorScheme {
    fun solid(c: Color) = c.compositeOver(bg)
    return if (isDark) darkColorScheme(
        primary = t1, onPrimary = bg, primaryContainer = s3, onPrimaryContainer = t1,
        secondary = aqua, onSecondary = bg, secondaryContainer = s3, onSecondaryContainer = t1,
        tertiary = lilac, onTertiary = bg, tertiaryContainer = s3, onTertiaryContainer = t1,
        error = rose, onError = bg, errorContainer = BrainColors.RoseContainer, onErrorContainer = Color(0xFFFFDAD6),
        background = bg, onBackground = t1, surface = bg, onSurface = t1,
        surfaceVariant = s3, onSurfaceVariant = t2,
        surfaceContainerLowest = bg, surfaceContainerLow = s1, surfaceContainer = s2,
        surfaceContainerHigh = s3, surfaceContainerHighest = Color(0xFF303137),
        surfaceBright = Color(0xFF303137), surfaceDim = bg,
        outline = solid(line2), outlineVariant = solid(line),
        inverseSurface = t1, inverseOnSurface = bg, inversePrimary = bg, scrim = Color.Black,
    ) else lightColorScheme(
        primary = t1, onPrimary = bg, primaryContainer = s3, onPrimaryContainer = t1,
        secondary = aqua, onSecondary = Color.White, secondaryContainer = s3, onSecondaryContainer = t1,
        tertiary = lilac, onTertiary = Color.White, tertiaryContainer = s3, onTertiaryContainer = t1,
        error = rose, onError = Color.White, errorContainer = Color(0xFFFBE3E0), onErrorContainer = Color(0xFF5A1410),
        background = bg, onBackground = t1, surface = bg, onSurface = t1,
        surfaceVariant = s3, onSurfaceVariant = t2,
        surfaceContainerLowest = Color.White, surfaceContainerLow = s1, surfaceContainer = s2,
        surfaceContainerHigh = s3, surfaceContainerHighest = Color(0xFFDADAD5),
        surfaceBright = s1, surfaceDim = s3,
        outline = solid(line2), outlineVariant = solid(line),
        inverseSurface = t1, inverseOnSurface = bg, inversePrimary = bg, scrim = Color.Black,
    )
}

// ── Type: Geist + Geist Mono (bundled, SIL OFL 1.1 — assets/licenses/Geist-OFL.txt) ──

/** The two families; the platform decides where the font files come from (SPEC §204). */
expect object BrainFonts {
    val Geist: FontFamily
    val GeistMono: FontFamily
}

private val GeistFamily = BrainFonts.Geist
private val MonoFamily = BrainFonts.GeistMono

/**
 * The type scale of DESIGN.md, by role. Tracking in px from the prototype is
 * converted to sp (1 px ≈ 1 sp at the prototype's 1×).
 */
@Immutable
object BrainType {
    /** Greeting: 600 34/1.08, −1.1. */
    val display = TextStyle(fontFamily = GeistFamily, fontWeight = FontWeight.SemiBold, fontSize = 34.sp, lineHeight = 36.7.sp, letterSpacing = (-1.1).sp)
    /** Screen title: 600 30/1.1, −0.9. */
    val screenTitle = TextStyle(fontFamily = GeistFamily, fontWeight = FontWeight.SemiBold, fontSize = 30.sp, lineHeight = 33.sp, letterSpacing = (-0.9).sp)
    /** Big number: 600 30, −1, tabular. */
    val bigNumber = TextStyle(fontFamily = GeistFamily, fontWeight = FontWeight.SemiBold, fontSize = 30.sp, lineHeight = 30.sp, letterSpacing = (-1).sp, fontFeatureSettings = "tnum")
    /** Card title: 600 14.5. */
    val cardTitle = TextStyle(fontFamily = GeistFamily, fontWeight = FontWeight.SemiBold, fontSize = 14.5.sp, lineHeight = 18.sp)
    /** Body: 400 15/1.5. */
    val body = TextStyle(fontFamily = GeistFamily, fontWeight = FontWeight.Normal, fontSize = 15.sp, lineHeight = 22.5.sp)
    /** Small body: 400 14/1.45. */
    val bodySmall = TextStyle(fontFamily = GeistFamily, fontWeight = FontWeight.Normal, fontSize = 14.sp, lineHeight = 20.3.sp)
    /** Meta: 400 12.5 (t3). */
    val meta = TextStyle(fontFamily = GeistFamily, fontWeight = FontWeight.Normal, fontSize = 12.5.sp, lineHeight = 16.sp)
    /** Labels on chips / nav: 500 12.5. */
    val label = TextStyle(fontFamily = GeistFamily, fontWeight = FontWeight.Medium, fontSize = 12.5.sp, lineHeight = 14.sp)
    /** Nav label: 500 11. */
    val navLabel = TextStyle(fontFamily = GeistFamily, fontWeight = FontWeight.Medium, fontSize = 11.sp, lineHeight = 11.sp)
    /** Overline: Mono 500 11, tracking 0.08em, UPPERCASE (t3). */
    val overline = TextStyle(fontFamily = MonoFamily, fontWeight = FontWeight.Medium, fontSize = 11.sp, lineHeight = 13.sp, letterSpacing = 0.08.em)
    /** Times / values: Mono 500 12. */
    val mono = TextStyle(fontFamily = MonoFamily, fontWeight = FontWeight.Medium, fontSize = 12.sp, lineHeight = 15.sp)

    // ── Roles for lists, reading and money. Nothing in the scale goes below 11 sp ([caption] is the floor). ──
    /** Long-form text (document preview, mail body, long bubbles): 400 16/24. */
    val reading = TextStyle(fontFamily = GeistFamily, fontWeight = FontWeight.Normal, fontSize = 16.sp, lineHeight = 24.sp)
    /** Title of a list row: 500 16/22. */
    val listTitle = TextStyle(fontFamily = GeistFamily, fontWeight = FontWeight.Medium, fontSize = 16.sp, lineHeight = 22.sp)
    /** The same title while the row is unread: 600 16/22. */
    val listTitleUnread = listTitle.copy(fontWeight = FontWeight.SemiBold)
    /** Snippet or subtitle of a list row: 400 13/18. */
    val listMeta = TextStyle(fontFamily = GeistFamily, fontWeight = FontWeight.Normal, fontSize = 13.sp, lineHeight = 18.sp)
    /** Time, edited, read markers, rail labels: Mono 500 11/14. The floor of the type scale. */
    val caption = TextStyle(fontFamily = MonoFamily, fontWeight = FontWeight.Medium, fontSize = 11.sp, lineHeight = 14.sp)
    /** Title of a pushed screen (thread, settings, detail): 600 20/26, −0.3. */
    val topBarTitle = TextStyle(fontFamily = GeistFamily, fontWeight = FontWeight.SemiBold, fontSize = 20.sp, lineHeight = 26.sp, letterSpacing = (-0.3).sp)
    /** Any amount of money inside a row: body with tabular figures. */
    val amount = body.copy(fontFeatureSettings = "tnum")
    /** The figure a screen is about (net worth, budget left): 600 34/36, tabular. */
    val amountHero = bigNumber.copy(fontSize = 34.sp, lineHeight = 36.sp)
}

/** Material's scale mapped onto Geist (legacy screens keep their roles, new font). */
val BrainTypography = Typography(
    displaySmall = BrainType.display,
    headlineLarge = BrainType.screenTitle,
    headlineMedium = TextStyle(fontFamily = GeistFamily, fontWeight = FontWeight.SemiBold, fontSize = 28.sp, lineHeight = 32.sp, letterSpacing = (-0.8).sp),
    headlineSmall = TextStyle(fontFamily = GeistFamily, fontWeight = FontWeight.SemiBold, fontSize = 22.sp, lineHeight = 27.sp, letterSpacing = (-0.5).sp),
    titleLarge = TextStyle(fontFamily = GeistFamily, fontWeight = FontWeight.SemiBold, fontSize = 19.sp, lineHeight = 24.sp, letterSpacing = (-0.3).sp),
    titleMedium = TextStyle(fontFamily = GeistFamily, fontWeight = FontWeight.SemiBold, fontSize = 15.sp, lineHeight = 20.sp, letterSpacing = (-0.2).sp),
    titleSmall = TextStyle(fontFamily = GeistFamily, fontWeight = FontWeight.SemiBold, fontSize = 14.5.sp, lineHeight = 19.sp),
    bodyLarge = TextStyle(fontFamily = GeistFamily, fontWeight = FontWeight.Normal, fontSize = 15.5.sp, lineHeight = 24.sp),
    bodyMedium = TextStyle(fontFamily = GeistFamily, fontWeight = FontWeight.Normal, fontSize = 14.sp, lineHeight = 20.3.sp),
    bodySmall = TextStyle(fontFamily = GeistFamily, fontWeight = FontWeight.Normal, fontSize = 12.5.sp, lineHeight = 17.sp),
    labelLarge = TextStyle(fontFamily = GeistFamily, fontWeight = FontWeight.Medium, fontSize = 13.5.sp, lineHeight = 18.sp),
    labelMedium = TextStyle(fontFamily = GeistFamily, fontWeight = FontWeight.Medium, fontSize = 12.sp, lineHeight = 16.sp, letterSpacing = 0.2.sp),
    labelSmall = TextStyle(fontFamily = MonoFamily, fontWeight = FontWeight.Medium, fontSize = 11.sp, lineHeight = 14.sp, letterSpacing = 0.06.em),
)

// ── Shape and spacing ───────────────────────────────────────────────────────

/** Radii of DESIGN.md. */
object Radii {
    val card = 22.dp
    val tile = 20.dp
    val iconTile = 12.dp
    val pill = 999.dp
    /** File and image thumbnails. */
    val thumb = 8.dp
    /** Text fields and inputs. */
    val field = 16.dp
    /** Bottom sheets and large dialogs. */
    val sheet = 28.dp
    /** Chat bubbles; the corner that carries the tail uses [bubbleTail]. */
    val bubble = 20.dp
    val bubbleTail = 6.dp
    /** Inline banners. */
    val banner = 16.dp
    /** Thin progress and divider bars. */
    val bar = 2.dp
    /** Slim progress tracks. */
    val track = 3.dp
    /** Small swatches and keycaps. */
    val micro = 4.dp
    /** Checkboxes and small tags. */
    val tag = 6.dp
    /** Compact chips and list highlights. */
    val chip = 10.dp
    /** Tappable list rows and drawer items. */
    val row = 14.dp
    /** Medium panels between a banner and a card. */
    val panel = 18.dp
    /** Floating dialogs and overlay panels. */
    val dialog = 24.dp
}

/**
 * The font sizes of the scale, for the places that fine-tune a [BrainType] role with `.copy(fontSize = ...)` or build a
 * [TextStyle] by hand (widgets). Prefer a [BrainType] role as is; use these instead of a raw `N.sp`.
 */
object BrainFontSize {
    val s11 = 11.sp
    val s11_5 = 11.5.sp
    val s12 = 12.sp
    val s12_5 = 12.5.sp
    val s13 = 13.sp
    val s13_5 = 13.5.sp
    val s14 = 14.sp
    val s14_5 = 14.5.sp
    val s15 = 15.sp
    val s15_5 = 15.5.sp
    val s16 = 16.sp
    val s17 = 17.sp
    val s18 = 18.sp
    val s19 = 19.sp
    val s21 = 21.sp
    val s22 = 22.sp
    val s26 = 26.sp
    val s28 = 28.sp
    val s32 = 32.sp
    val s36 = 36.sp
    val s46 = 46.sp
}

val BrainShapes = Shapes(
    extraSmall = RoundedCornerShape(8.dp),
    small = RoundedCornerShape(12.dp),
    medium = RoundedCornerShape(16.dp),
    large = RoundedCornerShape(Radii.card),
    extraLarge = RoundedCornerShape(28.dp),
)

/** Spacing: one scale, multiples of 4 (cards 10 apart, 14 screen margin, list rows 20). */
object Space {
    val xs = 4.dp
    val sm = 8.dp
    val md = 12.dp
    val lg = 16.dp
    val xl = 24.dp
    val xxl = 32.dp
    val gutter = 20.dp
    /** Screen margin for cards. */
    val margin = 14.dp
    /** Between cards. */
    val cardGap = 10.dp
}

/**
 * Elevation layer (web `--elev-0..3`). The UI is flat by default: only floating
 * things (menus, raised cards, dialogs) carry a shadow, and on dark surfaces
 * the border does most of the work.
 */
object Elevation {
    val e0 = 0.dp
    val e1 = 1.dp
    val e2 = 6.dp
    val e3 = 12.dp
}

/** Durations (web `--dur-fast/base/slow`), in ms. Callers that honour reduce-motion pass 0. */
object Dur {
    const val FAST = 120
    const val BASE = 250
    const val SLOW = 400
}

/** Accessibility: the smallest touch target (web `--hit-min`). */
object TouchTarget {
    val min = 48.dp
}

/** Motion: Material 3 emphasized curves and soft springs; theme switch 0.4 s. */
object Motion {
    val Emphasized = CubicBezierEasing(0.2f, 0f, 0f, 1f)
    val EmphasizedDecelerate = CubicBezierEasing(0.05f, 0.7f, 0.1f, 1f)
    const val THEME_MS = 400
    fun <T> enter(ms: Int = 420): FiniteAnimationSpec<T> = tween(ms, easing = EmphasizedDecelerate)
    fun <T> exit(ms: Int = 200): FiniteAnimationSpec<T> = tween(ms, easing = Emphasized)
    fun <T> soft(): FiniteAnimationSpec<T> = spring(dampingRatio = 0.85f, stiffness = 380f)
}

val LocalBrainPalette = staticCompositionLocalOf { DarkPalette }

/** Accessors for the current theme's tokens and type (like [MaterialTheme]). */
object BrainTheme {
    val colors: BrainPalette
        @Composable @ReadOnlyComposable get() = LocalBrainPalette.current
    val type: BrainType get() = BrainType
}

/** Resolves [mode] against the system setting. */
@Composable
fun ThemeMode.isDark(): Boolean = when (this) {
    ThemeMode.SYSTEM -> isSystemInDarkTheme()
    ThemeMode.LIGHT -> false
    ThemeMode.DARK -> true
}

/**
 * The theme of every app. [mode] defaults to DARK so screens and overlays that
 * are not ready for light (other apps, lock screen, caller card) stay as they
 * were; Second Brain passes the user's choice ([ThemeSettings]).
 */
@Composable
fun BrainTheme(mode: ThemeMode = ThemeMode.DARK, maxContentWidth: Dp = Dp.Unspecified, content: @Composable () -> Unit) {
    val dark = mode.isDark()
    val target = if (dark) DarkPalette else LightPalette
    // background transitions over 0.4 s (README «Interactions & motion»)
    val bg by animateColorAsState(target.bg, tween(Motion.THEME_MS), label = "bg")
    val palette = remember(target, bg) { target.copy(bg = bg) }
    val scheme = remember(palette) { palette.toColorScheme() }
    CompositionLocalProvider(LocalBrainPalette provides palette) {
        MaterialTheme(colorScheme = scheme, typography = BrainTypography, shapes = BrainShapes) {
            if (maxContentWidth == Dp.Unspecified) content()
            else CenteredColumn(maxContentWidth, palette.bg, content)
        }
    }
}

/**
 * The whole app at most [maxWidth] wide, centred on the theme's background: on an iPad (or any very wide window) a phone layout
 * stays a readable column instead of stretching edge to edge. [maxWidth] is [Dp.Unspecified] on phones, where nothing changes.
 */
@Composable
private fun CenteredColumn(maxWidth: Dp, background: Color, content: @Composable () -> Unit) {
    Box(Modifier.fillMaxSize().background(background), contentAlignment = Alignment.TopCenter) {
        // clipped: a drawer parked off the left edge of the column must not show in the margin
        Box(Modifier.widthIn(max = maxWidth).fillMaxSize().clipToBounds()) { content() }
    }
}

/** Width of a phone-layout app on a wide window (dp): about an iPhone Pro Max in landscape, a comfortable column on an iPad. */
val PhoneColumnMaxWidth: Dp = 640.dp

/** The local hour of the day, 0..23 (platform clock). */
internal expect fun currentHourOfDay(): Int
