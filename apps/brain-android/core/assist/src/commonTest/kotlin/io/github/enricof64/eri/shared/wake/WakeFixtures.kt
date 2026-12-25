// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.wake

import io.github.enricof64.eri.shared.assist.voice.wake.SentencePieceVocab

/**
 * A subset of the pieces (with their real scores) of the `bpe.model` in the KWS pack
 * (sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01, Apache-2.0): every single letter plus the
 * pieces the tests need. Segmentations were cross-checked against the full 500-piece model and against
 * the pack's own `keywords.txt` («HEY SIRI» = ▁HE Y ▁S I RI, «HELLO WORLD» = ▁HE LL O ▁WORLD).
 */
object WakeFixtures {
    private val PIECES = listOf(
        "'|-4.321369",
        "-|-6.249705",
        "A|-4.752318",
        "AN|-5.980638",
        "B|-5.118010",
        "C|-4.663653",
        "CH|-5.559915",
        "D|-4.226466",
        "E|-4.197028",
        "ED|-4.523196",
        "F|-5.307463",
        "G|-5.024460",
        "H|-6.174780",
        "I|-5.194803",
        "IM|-6.947432",
        "IST|-6.833780",
        "J|-7.263144",
        "K|-5.440167",
        "L|-5.047729",
        "LA|-6.279338",
        "LE|-5.342484",
        "LL|-5.572025",
        "LU|-6.802446",
        "M|-4.591458",
        "MA|-6.839602",
        "N|-4.164216",
        "O|-4.662650",
        "P|-4.773221",
        "PH|-7.616779",
        "Q|-9.857651",
        "R|-4.705467",
        "RE|-4.813170",
        "RI|-5.532841",
        "RY|-6.380618",
        "S|-2.973654",
        "T|-3.568268",
        "TER|-5.871149",
        "U|-4.803084",
        "V|-6.091509",
        "W|-5.485572",
        "X|-6.743147",
        "Y|-4.518289",
        "Z|-6.659698",
        "▁|-4.624164",
        "▁A|-3.935781",
        "▁AS|-5.866762",
        "▁C|-5.245782",
        "▁COMP|-7.112218",
        "▁E|-5.398815",
        "▁HE|-5.315312",
        "▁JA|-7.923938",
        "▁MA|-6.198655",
        "▁ME|-5.754178",
        "▁NO|-6.330205",
        "▁S|-4.973779",
        "▁WORLD|-7.700652",
    )

    /** The same pieces as a serialized SentencePiece ModelProto (plus fields the parser must skip). */
    fun modelBytes(): ByteArray {
        val out = ArrayList<Byte>()
        fun varint(v0: Long) { var v = v0; while (v >= 0x80) { out.add(((v and 0x7f) or 0x80).toByte()); v = v ushr 7 }; out.add(v.toByte()) }
        // field 2 (trainer_spec) as an opaque length-delimited blob, before the pieces
        varint(2L shl 3 or 2); varint(3); out.addAll(listOf<Byte>(1, 2, 3))
        for (l in PIECES) {
            val text = l.substringBefore('|')
            val score = l.substringAfter('|').toFloat()
            val p = ArrayList<Byte>()
            fun pv(v0: Long) { var v = v0; while (v >= 0x80) { p.add(((v and 0x7f) or 0x80).toByte()); v = v ushr 7 }; p.add(v.toByte()) }
            val tb = text.encodeToByteArray()
            pv(1L shl 3 or 2); pv(tb.size.toLong()); tb.forEach { p.add(it) }
            pv(2L shl 3 or 5); val bits = score.toRawBits(); for (k in 0 until 4) p.add(((bits ushr (8 * k)) and 0xff).toByte())
            pv(3L shl 3 or 0); pv(1)
            varint(1L shl 3 or 2); varint(p.size.toLong()); out.addAll(p)
        }
        // a control piece (type 3) and field 3 (normalizer_spec): must be ignored
        val ctl = "<s>".encodeToByteArray()
        varint(1L shl 3 or 2); varint((ctl.size + 2 + 2).toLong())
        varint(1L shl 3 or 2); varint(ctl.size.toLong()); ctl.forEach { out.add(it) }
        varint(3L shl 3 or 0); varint(3)
        varint(3L shl 3 or 2); varint(2); out.addAll(listOf<Byte>(9, 9))
        return out.toByteArray()
    }

    val vocab: SentencePieceVocab by lazy { SentencePieceVocab.parse(modelBytes()) }
}
