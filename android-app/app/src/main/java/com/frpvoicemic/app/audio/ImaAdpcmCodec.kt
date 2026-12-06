package com.frpvoicemic.app.audio

object FrameProtocol {
    const val MAGIC = 0xA1
    const val CODEC_PCM = 0x01
    const val CODEC_ADPCM = 0x02

    const val SAMPLE_RATE = 16000
    const val CHANNELS = 1
    const val FRAME_MS = 20
    const val SAMPLE_COUNT = 320

    const val HEADER_SIZE = 10
    const val ADPCM_BLOCK_HEADER_SIZE = 4
    const val ADPCM_FRAME_SIZE = 174
    const val PCM_FRAME_SIZE = 650

    fun pcmFrame(samples: ShortArray, seq: Int): ByteArray {
        require(samples.size == SAMPLE_COUNT) { "PCM frame must contain $SAMPLE_COUNT samples" }
        val frame = ByteArray(PCM_FRAME_SIZE)
        writeHeader(frame, CODEC_PCM, seq, samples.size)
        var offset = HEADER_SIZE
        for (sample in samples) {
            val value = sample.toInt()
            frame[offset++] = (value and 0xFF).toByte()
            frame[offset++] = ((value shr 8) and 0xFF).toByte()
        }
        return frame
    }

    internal fun writeHeader(frame: ByteArray, codecId: Int, seq: Int, sampleCount: Int) {
        frame[0] = MAGIC.toByte()
        frame[1] = codecId.toByte()
        frame[2] = (seq and 0xFF).toByte()
        frame[3] = ((seq ushr 8) and 0xFF).toByte()
        frame[4] = ((seq ushr 16) and 0xFF).toByte()
        frame[5] = ((seq ushr 24) and 0xFF).toByte()
        frame[6] = (sampleCount and 0xFF).toByte()
        frame[7] = ((sampleCount ushr 8) and 0xFF).toByte()
        frame[8] = ((sampleCount ushr 16) and 0xFF).toByte()
        frame[9] = ((sampleCount ushr 24) and 0xFF).toByte()
    }
}

object ImaAdpcmEncoder {
    val INDEX_TABLE = intArrayOf(
        -1, -1, -1, -1, 2, 4, 6, 8,
        -1, -1, -1, -1, 2, 4, 6, 8
    )

    val STEP_TABLE = intArrayOf(
        7, 8, 9, 10, 11, 12, 13, 14, 16, 17,
        19, 21, 23, 25, 28, 31, 34, 37, 41, 45,
        50, 55, 60, 66, 73, 80, 88, 97, 107, 118,
        130, 143, 157, 173, 190, 209, 230, 253, 279, 307,
        337, 371, 408, 449, 494, 544, 598, 658, 724, 796,
        876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066,
        2272, 2499, 2749, 3024, 3327, 3660, 4026, 4428, 4871, 5358,
        5894, 6484, 7132, 7845, 8630, 9493, 10442, 11487, 12635, 13899,
        15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794, 32767
    )

    fun encodeFrame(samples: ShortArray, seq: Int): ByteArray {
        require(samples.size == FrameProtocol.SAMPLE_COUNT) {
            "ADPCM frame must contain ${FrameProtocol.SAMPLE_COUNT} samples"
        }

        var bestPayload: EncodedPayload? = null
        for (initialIndex in candidateIndices(samples)) {
            val candidate = encodePayload(samples, initialIndex)
            if (bestPayload == null || candidate.error < bestPayload.error) {
                bestPayload = candidate
            }
        }

        val payload = requireNotNull(bestPayload).payload
        val frame = ByteArray(FrameProtocol.HEADER_SIZE + payload.size)
        FrameProtocol.writeHeader(frame, FrameProtocol.CODEC_ADPCM, seq, samples.size)
        System.arraycopy(payload, 0, frame, FrameProtocol.HEADER_SIZE, payload.size)
        return frame
    }

    private fun encodePayload(samples: ShortArray, initialIndex: Int): EncodedPayload {
        val payload = ByteArray(FrameProtocol.ADPCM_BLOCK_HEADER_SIZE + samples.size / 2)
        var predictor = samples[0].toInt()
        var index = initialIndex.coerceIn(0, 88)

        payload[0] = (predictor and 0xFF).toByte()
        payload[1] = ((predictor shr 8) and 0xFF).toByte()
        payload[2] = index.toByte()
        payload[3] = 0.toByte()

        var offset = FrameProtocol.ADPCM_BLOCK_HEADER_SIZE
        var pendingCode = -1
        var error = 0L

        for (i in 1 until samples.size) {
            val sample = samples[i].toInt()
            var diff = sample - predictor
            var code = 0

            if (diff < 0) {
                code = 8
                diff = -diff
            }

            val step = STEP_TABLE[index]
            var diffq = step shr 3

            if (diff >= step) {
                code = code or 4
                diff -= step
                diffq += step
            }
            if (diff >= (step shr 1)) {
                code = code or 2
                diff -= (step shr 1)
                diffq += (step shr 1)
            }
            if (diff >= (step shr 2)) {
                code = code or 1
                diffq += (step shr 2)
            }

            predictor = if ((code and 8) != 0) predictor - diffq else predictor + diffq
            predictor = predictor.coerceIn(-32768, 32767)
            index = (index + INDEX_TABLE[code]).coerceIn(0, 88)
            val delta = sample - predictor
            error += delta.toLong() * delta.toLong()

            if (pendingCode < 0) {
                pendingCode = code
            } else {
                payload[offset++] = ((pendingCode and 0x0F) or ((code and 0x0F) shl 4)).toByte()
                pendingCode = -1
            }
        }

        if (pendingCode >= 0) {
            payload[offset++] = (pendingCode and 0x0F).toByte()
        }

        check(offset == payload.size) { "ADPCM payload length mismatch: $offset" }
        return EncodedPayload(payload, error)
    }

    private fun candidateIndices(samples: ShortArray): IntArray {
        if (samples.size <= 4) {
            return (0..88).toList().toIntArray()
        }

        var diffSum = 0L
        val limit = minOf(samples.size, 65)
        for (i in 1 until limit) {
            diffSum += kotlin.math.abs(samples[i].toInt() - samples[i - 1].toInt()).toLong()
        }
        val average = diffSum.toDouble() / (limit - 1).coerceAtLeast(1)
        val estimate = maxOf(7.0, average * 1.4)

        var center = 0
        var centerDistance = Double.MAX_VALUE
        for (i in STEP_TABLE.indices) {
            val distance = kotlin.math.abs(STEP_TABLE[i] - estimate)
            if (distance < centerDistance) {
                centerDistance = distance
                center = i
            }
        }

        val candidates = sortedSetOf<Int>()
        candidates.add(0)
        candidates.add(88)
        var index = 0
        while (index < STEP_TABLE.size) {
            candidates.add(index)
            index += 8
        }
        for (delta in -6..6) {
            candidates.add((center + delta).coerceIn(0, 88))
        }
        return candidates.toIntArray()
    }

    private data class EncodedPayload(val payload: ByteArray, val error: Long)
}
