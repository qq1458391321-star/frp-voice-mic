package com.frpvoicemic.app.service

enum class StreamPhase {
    IDLE,
    CONNECTING,
    STREAMING,
    RECONNECTING,
    ERROR
}

data class StreamSnapshot(
    val active: Boolean,
    val phase: StreamPhase,
    val rttMs: Int,
    val sink: String,
    val rms: Float,
    val error: String
)

object StreamState {
    @Volatile
    private var active = false

    @Volatile
    private var phase = StreamPhase.IDLE

    @Volatile
    private var rttMs = -1

    @Volatile
    private var sink = ""

    @Volatile
    private var rms = 0f

    @Volatile
    private var error = ""

    fun onServiceStarted() {
        active = true
        phase = StreamPhase.CONNECTING
        rttMs = -1
        sink = ""
        rms = 0f
        error = ""
    }

    fun onConnecting() {
        phase = StreamPhase.CONNECTING
    }

    fun onConnected() {
        phase = StreamPhase.STREAMING
        error = ""
    }

    fun onReconnecting() {
        phase = StreamPhase.RECONNECTING
        rttMs = -1
    }

    fun onError(message: String) {
        phase = StreamPhase.ERROR
        error = message
    }

    fun onStopped() {
        active = false
        phase = StreamPhase.IDLE
        rttMs = -1
        sink = ""
        rms = 0f
        error = ""
    }

    fun updatePong(rtt: Int, sinkName: String) {
        rttMs = rtt
        sink = sinkName
    }

    fun updateSink(sinkName: String) {
        sink = sinkName
    }

    fun updateRms(value: Float) {
        rms = value
    }

    fun snapshot(): StreamSnapshot {
        return StreamSnapshot(
            active = active,
            phase = phase,
            rttMs = rttMs,
            sink = sink,
            rms = rms,
            error = error
        )
    }
}
