import Foundation

enum ImaAdpcmCodec {
    static let indexTable: [Int] = [
        -1, -1, -1, -1, 2, 4, 6, 8,
        -1, -1, -1, -1, 2, 4, 6, 8,
    ]

    static let stepTable: [Int] = [
        7, 8, 9, 10, 11, 12, 13, 14, 16, 17,
        19, 21, 23, 25, 28, 31, 34, 37, 41, 45,
        50, 55, 60, 66, 73, 80, 88, 97, 107, 118,
        130, 143, 157, 173, 190, 209, 230, 253, 279, 307,
        337, 371, 408, 449, 494, 544, 598, 658, 724, 796,
        876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066,
        2272, 2499, 2749, 3024, 3327, 3660, 4026, 4428, 4871, 5358,
        5894, 6484, 7132, 7845, 8630, 9493, 10442, 11487, 12635, 13899,
        15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794, 32767,
    ]

    static func encodeFrame(samples: [Int16], sequence: UInt32) -> Data {
        precondition(!samples.isEmpty, "ADPCM frame must contain samples")

        var bestPayload: Data?
        var bestError = Int64.max
        for initialIndex in candidateIndices(samples) {
            let candidate = encodePayload(samples: samples, initialIndex: initialIndex)
            if candidate.error < bestError {
                bestError = candidate.error
                bestPayload = candidate.payload
            }
        }

        var frame = FrameProtocol.makeHeader(
            codecID: FrameProtocol.codecADPCM,
            sequence: sequence,
            sampleCount: UInt32(samples.count)
        )
        frame.append(bestPayload ?? Data())
        return frame
    }

    static func decodeFrame(_ frame: Data) -> [Int16]? {
        guard frame.count >= FrameProtocol.headerSize,
              frame[0] == FrameProtocol.magic,
              frame[1] == FrameProtocol.codecADPCM,
              let sampleCountValue = FrameProtocol.readUInt32LE(frame, offset: 6)
        else {
            return nil
        }
        let sampleCount = Int(sampleCountValue)
        guard sampleCount > 0, sampleCount <= 48_000 else {
            return nil
        }
        let payload = frame.subdata(in: FrameProtocol.headerSize..<frame.count)
        return decodePayload(payload, sampleCount: sampleCount)
    }

    static func decodePayload(_ payload: Data, sampleCount: Int) -> [Int16]? {
        guard sampleCount > 0, payload.count >= 4 else {
            return nil
        }
        let expected = 4 + (sampleCount - 1 + 1) / 2
        guard payload.count == expected else {
            return nil
        }

        var predictor = Int(Int16(bitPattern: UInt16(payload[0]) | (UInt16(payload[1]) << 8)))
        var index = clampIndex(Int(payload[2]))
        var samples = [Int16](repeating: 0, count: sampleCount)
        samples[0] = Int16(clamping: predictor)
        var outputIndex = 1

        for byte in payload.dropFirst(4) {
            if outputIndex >= sampleCount {
                break
            }
            predictor = decodeNibble(
                predictor: predictor,
                index: &index,
                code: Int(byte & 0x0F)
            )
            samples[outputIndex] = Int16(clamping: predictor)
            outputIndex += 1

            if outputIndex >= sampleCount {
                break
            }
            predictor = decodeNibble(
                predictor: predictor,
                index: &index,
                code: Int((byte >> 4) & 0x0F)
            )
            samples[outputIndex] = Int16(clamping: predictor)
            outputIndex += 1
        }
        return samples
    }

    private static func encodePayload(
        samples: [Int16],
        initialIndex: Int
    ) -> (payload: Data, error: Int64) {
        let payloadSize = 4 + (samples.count - 1 + 1) / 2
        var payload = Data(capacity: payloadSize)

        var predictor = clampSample(Int(samples[0]))
        var index = clampIndex(initialIndex)
        FrameProtocol.appendLittleEndian(
            UInt16(bitPattern: Int16(predictor)),
            to: &payload
        )
        payload.append(UInt8(index))
        payload.append(0)

        var pendingCode: Int?
        var error: Int64 = 0

        for sampleValue in samples.dropFirst() {
            let sample = Int(sampleValue)
            var difference = sample - predictor
            var code = 0
            if difference < 0 {
                code = 8
                difference = -difference
            }

            let step = stepTable[index]
            var quantizedDifference = step >> 3
            if difference >= step {
                code |= 4
                difference -= step
                quantizedDifference += step
            }
            let halfStep = step >> 1
            if difference >= halfStep {
                code |= 2
                difference -= halfStep
                quantizedDifference += halfStep
            }
            let quarterStep = step >> 2
            if difference >= quarterStep {
                code |= 1
                quantizedDifference += quarterStep
            }

            predictor += (code & 8) != 0 ? -quantizedDifference : quantizedDifference
            predictor = clampSample(predictor)
            index = clampIndex(index + indexTable[code])

            let delta = sample - predictor
            error += Int64(delta * delta)

            if let lowCode = pendingCode {
                payload.append(UInt8((lowCode & 0x0F) | ((code & 0x0F) << 4)))
                pendingCode = nil
            } else {
                pendingCode = code
            }
        }

        if let lowCode = pendingCode {
            payload.append(UInt8(lowCode & 0x0F))
        }
        return (payload, error)
    }

    private static func candidateIndices(_ samples: [Int16]) -> [Int] {
        if samples.count <= 4 {
            return Array(0...88)
        }

        var differenceSum: Int64 = 0
        let limit = min(samples.count, 65)
        for index in 1..<limit {
            differenceSum += Int64(
                abs(Int(samples[index]) - Int(samples[index - 1]))
            )
        }
        let average = Double(differenceSum) / Double(max(1, limit - 1))
        let estimate = max(7.0, average * 1.4)

        var center = 0
        var centerDistance = Double.greatestFiniteMagnitude
        for index in stepTable.indices {
            let distance = abs(Double(stepTable[index]) - estimate)
            if distance < centerDistance {
                centerDistance = distance
                center = index
            }
        }

        var candidates = Set<Int>()
        candidates.insert(0)
        candidates.insert(stepTable.count - 1)
        var strideIndex = 0
        while strideIndex < stepTable.count {
            candidates.insert(strideIndex)
            strideIndex += 8
        }
        for delta in -6...6 {
            candidates.insert(min(stepTable.count - 1, max(0, center + delta)))
        }
        return candidates.sorted()
    }

    private static func decodeNibble(
        predictor: Int,
        index: inout Int,
        code: Int
    ) -> Int {
        let step = stepTable[index]
        var difference = step >> 3
        if (code & 4) != 0 {
            difference += step
        }
        if (code & 2) != 0 {
            difference += step >> 1
        }
        if (code & 1) != 0 {
            difference += step >> 2
        }

        var nextPredictor = predictor
        if (code & 8) != 0 {
            nextPredictor -= difference
        } else {
            nextPredictor += difference
        }
        nextPredictor = clampSample(nextPredictor)
        index = clampIndex(index + indexTable[code])
        return nextPredictor
    }

    private static func clampSample(_ value: Int) -> Int {
        min(32_767, max(-32_768, value))
    }

    private static func clampIndex(_ value: Int) -> Int {
        min(88, max(0, value))
    }
}
