// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.ui

import androidx.annotation.StringRes
import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.chat.code.CodeErrorKind

/** The Android resource of [codeErrorRes], for the places that have no Compose (notifications): the same texts, `res/values`. */
@StringRes
fun codeErrorStringRes(kind: CodeErrorKind): Int = when (kind) {
    CodeErrorKind.DISK_LOW -> R.string.code_err_disk_low
    CodeErrorKind.RUNNER_DOWN -> R.string.code_err_runner_down
    CodeErrorKind.NOT_CONFIGURED -> R.string.code_err_not_configured
    CodeErrorKind.STATE -> R.string.code_err_state
    CodeErrorKind.MODEL -> R.string.code_err_model
    CodeErrorKind.BUDGET_EXCEEDED -> R.string.code_err_budget_exceeded
    CodeErrorKind.FORBIDDEN -> R.string.code_err_forbidden
    CodeErrorKind.ENGINE_EXIT -> R.string.code_err_engine_exit
    CodeErrorKind.SANDBOX_NETWORK -> R.string.code_err_sandbox_network
    CodeErrorKind.SANDBOX_START -> R.string.code_err_sandbox_start
    CodeErrorKind.WORKSPACE_MISSING -> R.string.code_err_workspace_missing
    CodeErrorKind.RUNNER_RESTART -> R.string.code_err_runner_restart
    CodeErrorKind.BUDGET_CALLS -> R.string.code_err_budget_calls
    CodeErrorKind.BUDGET_WALL -> R.string.code_err_budget_wall
    CodeErrorKind.STALL -> R.string.code_err_stall
    CodeErrorKind.LOOP -> R.string.code_err_loop
    CodeErrorKind.MODEL_ERROR -> R.string.code_err_model_error
    CodeErrorKind.AUTO_CAP_WALL -> R.string.code_err_auto_cap_wall
    CodeErrorKind.AUTO_CAP_CALLS -> R.string.code_err_auto_cap_calls
    CodeErrorKind.AUTO_CAP_FAILURES -> R.string.code_err_auto_cap_failures
    CodeErrorKind.AUTO_PAUSED_FAILURES -> R.string.code_err_auto_paused_failures
    CodeErrorKind.AUTO_CONFIRM -> R.string.code_err_auto_confirm
    CodeErrorKind.MODE_WORKSPACE -> R.string.code_err_mode_workspace
    CodeErrorKind.OPENSPEC_CONSENT -> R.string.code_err_openspec_consent
    CodeErrorKind.MODE_NOT_STRICTER -> R.string.code_err_mode_not_stricter
    CodeErrorKind.MODE_BUSY -> R.string.code_err_mode_busy
    CodeErrorKind.PLAN_NONE -> R.string.code_err_plan_none
    CodeErrorKind.PLAN_FEEDBACK -> R.string.code_err_plan_feedback
    CodeErrorKind.PLAN_STATE -> R.string.code_err_plan_state
    CodeErrorKind.PLAN_BUSY -> R.string.code_err_plan_busy
    CodeErrorKind.SPACE_FORBIDDEN -> R.string.code_err_space_forbidden
    CodeErrorKind.PROJECT_REQUIRED -> R.string.code_err_project_required
    CodeErrorKind.NOT_PRIMARY -> R.string.code_err_not_primary
    CodeErrorKind.MODE_WORK -> R.string.code_err_mode_work
    CodeErrorKind.PERSONAL_ONLY -> R.string.code_err_personal_only
    CodeErrorKind.MANAGE_FORBIDDEN -> R.string.code_err_manage_forbidden
    CodeErrorKind.WORK_ONLY -> R.string.code_err_work_only
}
