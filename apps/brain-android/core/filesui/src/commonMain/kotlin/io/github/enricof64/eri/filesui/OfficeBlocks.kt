// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import io.github.enricof64.eri.files.FilesJson
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.booleanOrNull

/** The read-only blocks of SPEC 993.3 (`{format, truncated, blocks:[heading|para|item|table|image|slide]}`), parsed for drawing. */
sealed interface OfficeBlock {
    data class Heading(val level: Int, val text: String) : OfficeBlock
    data class Para(val text: String) : OfficeBlock
    data class Item(val text: String) : OfficeBlock
    data class Table(val name: String, val rows: List<List<String>>, val moreRows: Boolean, val moreCols: Boolean) : OfficeBlock
    data object Image : OfficeBlock
    data class Slide(val n: Int) : OfficeBlock
}

data class OfficeDoc(val format: String, val truncated: Boolean, val blocks: List<OfficeBlock>)

object OfficeBlocks {
    /** Never throws: a body that is not the expected shape is an empty document (the screen shows the details card). */
    fun parse(json: String): OfficeDoc {
        val root = runCatching { FilesJson.parseToJsonElement(json).jsonObject }.getOrNull() ?: return OfficeDoc("", false, emptyList())
        val blocks = (root["blocks"] as? JsonArray).orEmpty().mapNotNull { (it as? JsonObject)?.let(::block) }
        return OfficeDoc(str(root, "format"), (root["truncated"] as? JsonPrimitive)?.booleanOrNull ?: false, blocks)
    }

    private fun str(o: JsonObject, k: String) = (o[k] as? JsonPrimitive)?.contentOrNull.orEmpty()
    private fun flag(o: JsonObject, k: String) = (o[k] as? JsonPrimitive)?.booleanOrNull ?: false

    private fun block(o: JsonObject): OfficeBlock? = when (str(o, "t")) {
        "heading" -> OfficeBlock.Heading(((o["level"] as? JsonPrimitive)?.intOrNull ?: 1).coerceIn(1, 6), str(o, "text"))
        "para" -> OfficeBlock.Para(str(o, "text"))
        "item" -> OfficeBlock.Item(str(o, "text"))
        "image" -> OfficeBlock.Image
        "slide" -> OfficeBlock.Slide((o["n"] as? JsonPrimitive)?.intOrNull ?: 0)
        "table" -> OfficeBlock.Table(
            str(o, "name"),
            (o["rows"] as? JsonArray).orEmpty().map { r -> (r as? JsonArray).orEmpty().map { c -> (c as? JsonPrimitive)?.contentOrNull.orEmpty() } },
            flag(o, "more_rows"), flag(o, "more_cols"),
        )
        else -> null
    }

    private fun JsonArray?.orEmpty(): JsonArray = this ?: JsonArray(emptyList())
}
