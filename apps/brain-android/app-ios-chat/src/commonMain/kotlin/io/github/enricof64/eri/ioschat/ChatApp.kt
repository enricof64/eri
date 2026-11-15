package io.github.enricof64.eri.ioschat

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.ThemeMode

/** The first iOS screen: ERI's orb in every mode, on the shared design system. The chat comes next. */
@Composable
fun ChatApp() {
    BrainTheme(ThemeMode.SYSTEM) {
        Surface(modifier = Modifier.fillMaxSize(), color = BrainTheme.colors.bg) {
            var mode by remember { mutableStateOf(OrbMode.IDLE) }
            Column(
                modifier = Modifier.fillMaxSize().padding(24.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.Center,
            ) {
                Text("ERI", style = BrainType.display, color = BrainTheme.colors.t1)
                Spacer(Modifier.height(24.dp))
                EriOrb(size = 240.dp, mode = mode, style = OrbStyle.Hero)
                Spacer(Modifier.height(32.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    for (m in listOf(OrbMode.IDLE, OrbMode.LISTENING, OrbMode.THINKING, OrbMode.SPEAKING)) {
                        FilterChip(selected = mode == m, onClick = { mode = m }, label = { Text(m.name.lowercase()) })
                    }
                }
            }
        }
    }
}
