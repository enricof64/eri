// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.theme

import java.util.Calendar

internal actual fun currentHourOfDay(): Int = Calendar.getInstance().get(Calendar.HOUR_OF_DAY)
