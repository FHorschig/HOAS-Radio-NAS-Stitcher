package com.fhorschig.radioprogram.ui.theme

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

val SlateBg = Color(0xFF0F172A)
val SlateSurface = Color(0xFF1E293B)
val SlateSurfaceAlt = Color(0xFF283548)
val SlateBorder = Color(0xFF334155)
val SkyAccent = Color(0xFF38BDF8)
val IndigoAccent = Color(0xFF818CF8)
val EmeraldOk = Color(0xFF34D399)
val AmberWarn = Color(0xFFFBBF24)
val RoseErr = Color(0xFFFB7185)
val TextPrimary = Color(0xFFF1F5F9)
val TextMuted = Color(0xFF94A3B8)

private val DarkColors = darkColorScheme(
    primary = SkyAccent,
    onPrimary = Color(0xFF082F49),
    secondary = IndigoAccent,
    onSecondary = Color(0xFF1E1B4B),
    background = SlateBg,
    onBackground = TextPrimary,
    surface = SlateSurface,
    onSurface = TextPrimary,
    surfaceVariant = SlateSurfaceAlt,
    onSurfaceVariant = TextMuted,
    outline = SlateBorder,
    error = RoseErr,
    onError = Color(0xFF4C0519),
)

@Composable
fun RadioProgramTheme(content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = DarkColors,
        content = content,
    )
}
