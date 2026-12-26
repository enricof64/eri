// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray

/**
 * The bodies the write routes take, built in ONE place with ONE field-set policy.
 *
 * Why it matters: the server fingerprints a batch entry as its JSON object WITHOUT `op_id`. A retry of an operation that sends
 * `"replace":false` where the first send had no `replace` (or `null` where the first send had nothing) is another request under the
 * same id: 409 `op_id_reused`. So the policy is fixed and total: a field a kind always has is always sent (`replace` on a move,
 * `create_only` on an upload open), an optional one is sent when it has a value and never as `null`.
 */
object OpsWire {
    fun batch(ops: List<FileOp>): JsonObject = buildJsonObject {
        putJsonArray("ops") { ops.forEach { add(op(it)) } }
    }

    fun op(o: FileOp): JsonObject = buildJsonObject {
        when (o) {
            is FileOp.Mkdir -> { put("op", "mkdir"); put("op_id", o.opId); put("path", o.path) }
            is FileOp.Move -> {
                put("op", "move"); put("op_id", o.opId); put("from", o.from); put("to", o.to); put("replace", o.replace)
                o.baseContentRev?.let { put("base_content_rev", it) }
                o.basePlaceRev?.let { put("base_place_rev", it) }
                o.expectedItem?.let { put("expected_item", it) }
            }
            is FileOp.Delete -> {
                put("op", "delete"); put("op_id", o.opId); put("path", o.path)
                o.baseContentRev?.let { put("base_content_rev", it) }
                o.basePlaceRev?.let { put("base_place_rev", it) }
                o.baseDirRev?.let { put("base_dir_rev", it) }
                o.expectedItem?.let { put("expected_item", it) }
            }
            is FileOp.RestoreTrash -> { put("op", "restore"); put("op_id", o.opId); put("trash_id", o.trashId) }
        }
    }

    /** `POST /uploads`: every field of [UploadRequest] is part of the fingerprint of its `op_id`, which the server checks at the commit. */
    fun openUpload(r: UploadRequest): JsonObject = buildJsonObject {
        put("op_id", r.opId); put("path", r.path); put("size", r.size); put("create_only", r.createOnly)
        r.hash?.let { put("hash", it) }
        r.baseContentRev?.let { put("base_content_rev", it) }
        r.basePlaceRev?.let { put("base_place_rev", it) }
    }

}
