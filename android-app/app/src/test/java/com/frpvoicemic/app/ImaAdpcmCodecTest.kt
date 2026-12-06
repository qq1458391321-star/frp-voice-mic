package com.frpvoicemic.app

import com.frpvoicemic.app.audio.FrameProtocol
import com.frpvoicemic.app.audio.ImaAdpcmEncoder
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.log10
import kotlin.math.sin
import kotlin.math.sqrt

class ImaAdpcmCodecTest {

    @Test
    fun frameLayoutIsExactlyTenPlusFourPlusOneHundredSixtyBytes() {
        val samples = ShortArray(FrameProtocol.SAMPLE_COUNT) { 1000 }
        val frame = ImaAdpcmEncoder.encodeFrame(samples, 0)

        assertEquals(174, frame.size)
        assertEquals(0xA1.toByte(), frame[0])
        assertEquals(0x02.toByte(), frame[1])
        assertEquals(0x00.toByte(), frame[2])
        assertEquals(0x00.toByte(), frame[3])
        assertEquals(0x00.toByte(), frame[4])
        assertEquals(0x00.toByte(), frame[5])
        assertEquals(0x40.toByte(), frame[6])
        assertEquals(0x01.toByte(), frame[7])
        assertEquals(0x00.toByte(), frame[8])
        assertEquals(0x00.toByte(), frame[9])

        assertEquals(0xE8.toByte(), frame[10])
        assertEquals(0x03.toByte(), frame[11])
        assertEquals(0x00.toByte(), frame[12])
        assertEquals(0x00.toByte(), frame[13])

        for (i in 14 until 174) {
            assertEquals(0x00.toByte(), frame[i])
        }
    }

    @Test
    fun fixedTestVectorMatchesByteForByte() {
        val samples = ShortArray(FrameProtocol.SAMPLE_COUNT) { 1000 }
        samples[1] = 1100
        samples[2] = 900
        samples[3] = 1200

        val frame = ImaAdpcmEncoder.encodeFrame(samples, 0x12345678)
        val expected = hexToBytes(
            "a1027856341240010000e8032000d2a580088008800880088008800880808080" +
                "0808080900000000000000000000000000000000000000000000000000000000" +
                "0000000000000000000000000000000000000000000000000000000000000000" +
                "0000000000000000000000000000000000000000000000000000000000000000" +
                "0000000000000000000000000000000000000000000000000000000000000000" +
                "0000000000000000000000000000"
        )
        assertArrayEquals(expected, frame)
    }

    @Test
    fun pcmFrameHasExpectedLengthAndLittleEndianPayload() {
        val samples = ShortArray(FrameProtocol.SAMPLE_COUNT) { (it - 160).toShort() }
        val frame = FrameProtocol.pcmFrame(samples, 7)

        assertEquals(650, frame.size)
        assertEquals(0x01.toByte(), frame[1])
        assertEquals(0x07.toByte(), frame[2])
        assertEquals(0x40.toByte(), frame[6])
        assertEquals(0x01.toByte(), frame[7])
        assertEquals(0x60.toByte(), frame[10])
        assertEquals(0xFF.toByte(), frame[11])
    }

    @Test
    fun sineWaveRoundTripHasHighSnrAndCorrelation() {
        val samples = ShortArray(FrameProtocol.SAMPLE_COUNT) { index ->
            (12000.0 * sin(2.0 * PI * 440.0 * index / FrameProtocol.SAMPLE_RATE))
                .toInt()
                .toShort()
        }

        val frame = ImaAdpcmEncoder.encodeFrame(samples, 0)
        val decoded = decode(frame)

        var signalEnergy = 0.0
        var noiseEnergy = 0.0
        var signalSum = 0.0
        var decodedSum = 0.0
        var signalSquareSum = 0.0
        var decodedSquareSum = 0.0
        var crossSum = 0.0
        var absoluteErrorSum = 0.0
        var maxError = 0.0

        for (i in samples.indices) {
            val original = samples[i].toDouble()
            val restored = decoded[i].toDouble()
            val error = original - restored
            val absoluteError = abs(error)
            signalEnergy += original * original
            noiseEnergy += error * error
            signalSum += original
            decodedSum += restored
            signalSquareSum += original * original
            decodedSquareSum += restored * restored
            crossSum += original * restored
            absoluteErrorSum += absoluteError
            if (absoluteError > maxError) maxError = absoluteError
        }

        val snr = 10.0 * log10(signalEnergy / noiseEnergy.coerceAtLeast(1.0))
        val count = samples.size.toDouble()
        val covariance = crossSum / count - (signalSum / count) * (decodedSum / count)
        val signalVariance = signalSquareSum / count - (signalSum / count) * (signalSum / count)
        val decodedVariance = decodedSquareSum / count - (decodedSum / count) * (decodedSum / count)
        val correlation = covariance / sqrt(signalVariance * decodedVariance)
        val meanError = absoluteErrorSum / count

        assertTrue("SNR should be high, actual=$snr", snr > 30.0)
        assertTrue("Correlation should be high, actual=$correlation", correlation > 0.99)
        assertTrue("Max error should be small, actual=$maxError", maxError < 600.0)
        assertTrue("Mean error should be small, actual=$meanError", meanError < 250.0)
    }

    private fun hexToBytes(hex: String): ByteArray {
        require(hex.length % 2 == 0)
        return ByteArray(hex.length / 2) { index ->
            hex.substring(index * 2, index * 2 + 2).toInt(16).toByte()
        }
    }

    private fun decode(frame: ByteArray): ShortArray {
        require(frame.size == FrameProtocol.ADPCM_FRAME_SIZE)

        var predictor = (
            (frame[10].toInt() and 0xFF) or
                ((frame[11].toInt() and 0xFF) shl 8)
            ).toShort().toInt()
        var index = frame[12].toInt() and 0xFF

        val decoded = ShortArray(FrameProtocol.SAMPLE_COUNT)
        decoded[0] = predictor.toShort()
        var outputIndex = 1

        fun decodeNibble(code: Int): Short {
            val step = ImaAdpcmEncoder.STEP_TABLE[index]
            var diffq = step shr 3
            if ((code and 4) != 0) diffq += step
            if ((code and 2) != 0) diffq += step shr 1
            if ((code and 1) != 0) diffq += step shr 2

            predictor = if ((code and 8) != 0) predictor - diffq else predictor + diffq
            predictor = predictor.coerceIn(-32768, 32767)
            index = (index + ImaAdpcmEncoder.INDEX_TABLE[code]).coerceIn(0, 88)
            return predictor.toShort()
        }

        for (i in 14 until frame.size) {
            val packed = frame[i].toInt() and 0xFF
            decoded[outputIndex++] = decodeNibble(packed and 0x0F)
            if (outputIndex < decoded.size) {
                decoded[outputIndex++] = decodeNibble((packed shr 4) and 0x0F)
            }
        }

        return decoded
    }
}
