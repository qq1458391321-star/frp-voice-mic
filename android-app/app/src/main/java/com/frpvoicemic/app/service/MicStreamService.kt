package com.frpvoicemic.app.service

import android.Manifest
import android.annotation.SuppressLint
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.media.AudioRecord
import android.media.MediaRecorder
import android.media.audiofx.AutomaticGainControl
import android.media.audiofx.NoiseSuppressor
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager
import android.os.VibrationEffect
import android.os.Vibrator
import android.os.VibratorManager
import android.util.Log
import android.widget.Toast
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import com.frpvoicemic.app.MainActivity
import com.frpvoicemic.app.R
import com.frpvoicemic.app.audio.FrameProtocol
import com.frpvoicemic.app.audio.ImaAdpcmEncoder
import com.frpvoicemic.app.net.WsUrlBuilder
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString
import org.json.JSONObject
import java.util.concurrent.TimeUnit
import kotlin.math.sqrt

class MicStreamService : Service() {

    private lateinit var notificationManager: NotificationManager
    private val mainHandler = Handler(Looper.getMainLooper())

    private val httpClient: OkHttpClient by lazy {
        OkHttpClient.Builder()
            .connectTimeout(10, TimeUnit.SECONDS)
            .readTimeout(0, TimeUnit.MILLISECONDS)
            .writeTimeout(10, TimeUnit.SECONDS)
            .retryOnConnectionFailure(true)
            .build()
    }

    @Volatile
    private var running = false

    @Volatile
    private var userStopped = false

    @Volatile
    private var connected = false

    @Volatile
    private var webSocket: WebSocket? = null

    @Volatile
    private var capturing = false

    @Volatile
    private var captureGeneration = 0

    private var audioThread: Thread? = null
    private var wakeLock: PowerManager.WakeLock? = null

    @Volatile
    private var activeRecorder: AudioRecord? = null

    private var server = ""
    private var token = ""
    private var codec = "adpcm"
    private var sourceMode = "voice"
    private var sequence = 0

    private var reconnectAttempt = 0
    private var reconnectScheduled = false
    private var disconnectNotified = false

    private val reconnectRunnable = Runnable {
        synchronized(this) {
            reconnectScheduled = false
        }
        if (running && !userStopped) {
            connectWebSocket()
        }
    }

    private val heartbeatRunnable = object : Runnable {
        override fun run() {
            if (!running || !connected) return
            val socket = webSocket ?: return
            val timestamp = System.currentTimeMillis()
            val ping = JSONObject()
                .put("type", "ping")
                .put("ts", timestamp)
                .toString()
            try {
                socket.send(ping)
            } catch (_: Throwable) {
            }
            mainHandler.postDelayed(this, 3_000L)
        }
    }

    private val notificationTicker = object : Runnable {
        override fun run() {
            if (!running) return
            try {
                notificationManager.notify(NOTIF_ID, buildNotification(notificationText()))
            } catch (_: Throwable) {
            }
            mainHandler.postDelayed(this, 1_000L)
        }
    }

    override fun onCreate() {
        super.onCreate()
        notificationManager = getSystemService(NotificationManager::class.java)
        createNotificationChannel()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_START -> {
                if (!running) {
                    startSession(intent)
                }
            }
            ACTION_STOP -> stopSession()
        }
        return START_NOT_STICKY
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onDestroy() {
        userStopped = true
        running = false
        capturing = false
        captureGeneration++
        mainHandler.removeCallbacksAndMessages(null)
        webSocket?.close(1000, "service destroy")
        webSocket = null
        connected = false
        try {
            activeRecorder?.stop()
        } catch (_: Throwable) {
        }
        releaseWakeLock()
        StreamState.onStopped()
        super.onDestroy()
    }

    private fun startSession(intent: Intent) {
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO)
            != PackageManager.PERMISSION_GRANTED
        ) {
            StreamState.onError("缺少麦克风权限")
            Toast.makeText(this, R.string.toast_need_record, Toast.LENGTH_LONG).show()
            stopSelf()
            return
        }

        server = intent.getStringExtra(EXTRA_SERVER).orEmpty()
        token = intent.getStringExtra(EXTRA_TOKEN).orEmpty()
        codec = if (intent.getStringExtra(EXTRA_CODEC) == "pcm") "pcm" else "adpcm"
        sourceMode = if (intent.getStringExtra(EXTRA_SOURCE) == "raw") "raw" else "voice"

        running = true
        userStopped = false
        connected = false
        sequence = 0
        reconnectAttempt = 0
        reconnectScheduled = false
        disconnectNotified = false

        try {
            startForegroundCompat(getString(R.string.notification_connecting))
        } catch (t: Throwable) {
            Log.e(TAG, "Foreground service start failed", t)
            Toast.makeText(this, "前台服务启动失败", Toast.LENGTH_LONG).show()
            stopSelf()
            return
        }
        acquireWakeLock()
        StreamState.onServiceStarted()
        startNotificationTicker()
        startAudio()
        connectWebSocket()
    }

    private fun stopSession() {
        val wasActive = running || StreamState.snapshot().active
        if (!wasActive) {
            stopSelf()
            return
        }

        userStopped = true
        running = false
        connected = false
        capturing = false
        captureGeneration++
        mainHandler.removeCallbacksAndMessages(null)
        webSocket?.close(1000, "client stop")
        webSocket = null
        try {
            activeRecorder?.stop()
        } catch (_: Throwable) {
        }

        val thread = audioThread
        audioThread = null
        if (thread != null && thread !== Thread.currentThread()) {
            try {
                thread.join(300L)
            } catch (_: InterruptedException) {
                Thread.currentThread().interrupt()
            }
        }

        releaseWakeLock()
        StreamState.onStopped()
        stopForeground(Service.STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    private fun startNotificationTicker() {
        mainHandler.removeCallbacks(notificationTicker)
        mainHandler.post(notificationTicker)
    }

    @Synchronized
    private fun connectWebSocket() {
        if (!running || userStopped) return

        StreamState.onConnecting()
        val url = try {
            WsUrlBuilder.build(server, token)
        } catch (t: Throwable) {
            StreamState.onError("服务器地址无效")
            Toast.makeText(this, "服务器地址无效", Toast.LENGTH_LONG).show()
            stopSession()
            return
        }

        val request = try {
            Request.Builder()
                .url(url)
                .header("Authorization", "Bearer $token")
                .build()
        } catch (t: Throwable) {
            Log.w(TAG, "Invalid WebSocket URL", t)
            StreamState.onError("服务器地址无效")
            Toast.makeText(this, "服务器地址无效", Toast.LENGTH_LONG).show()
            stopSession()
            return
        }

        try {
            webSocket = httpClient.newWebSocket(request, socketListener)
        } catch (t: Throwable) {
            Log.w(TAG, "WebSocket connect failed", t)
            handleDisconnect(null, t.message)
        }
    }

    private val socketListener = object : WebSocketListener() {
        override fun onOpen(webSocket: WebSocket, response: Response) {
            if (!running || userStopped) {
                webSocket.close(1000, "stopped")
                return
            }

            synchronized(this@MicStreamService) {
                val current = this@MicStreamService.webSocket
                if (current != null && current !== webSocket) {
                    webSocket.close(1000, "superseded")
                    return
                }
                this@MicStreamService.webSocket = webSocket
                reconnectAttempt = 0
                reconnectScheduled = false
                mainHandler.removeCallbacks(reconnectRunnable)
            }

            if (!sendHello(webSocket)) {
                handleDisconnect(webSocket, "hello send failed")
                return
            }
            connected = true
            StreamState.onConnected()
            mainHandler.removeCallbacks(heartbeatRunnable)
            mainHandler.postDelayed(heartbeatRunnable, 3_000L)
        }

        override fun onMessage(webSocket: WebSocket, text: String) {
            try {
                val message = JSONObject(text)
                when (message.optString("type")) {
                    "pong" -> {
                        val sentAt = message.optLong("ts", 0L)
                        if (sentAt > 0L) {
                            val rtt = (System.currentTimeMillis() - sentAt)
                                .coerceIn(0L, 60_000L)
                                .toInt()
                            StreamState.updatePong(rtt, message.optString("sink", ""))
                        }
                    }
                    "status" -> {
                        StreamState.updateSink(message.optString("sink", ""))
                    }
                }
            } catch (_: Throwable) {
            }
        }

        override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
            webSocket.close(1000, null)
        }

        override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
            handleDisconnect(webSocket, "closed: $code")
        }

        override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
            Log.w(TAG, "WebSocket failure", t)
            val statusCode = response?.code
            if (statusCode == 401 || statusCode == 403) {
                mainHandler.post {
                    if (running && !userStopped) {
                        StreamState.onError("Token 错误")
                        Toast.makeText(
                            this@MicStreamService,
                            R.string.toast_token_error,
                            Toast.LENGTH_LONG
                        ).show()
                        stopSession()
                    }
                }
                return
            }
            handleDisconnect(webSocket, t.message)
        }
    }

    private fun sendHello(socket: WebSocket): Boolean {
        val hello = JSONObject()
            .put("type", "hello")
            .put("codec", codec)
            .put("sample_rate", FrameProtocol.SAMPLE_RATE)
            .put("channels", FrameProtocol.CHANNELS)
            .put("frame_ms", FrameProtocol.FRAME_MS)
            .toString()
        return try {
            socket.send(hello)
        } catch (_: Throwable) {
            false
        }
    }

    @Synchronized
    private fun handleDisconnect(source: WebSocket?, reason: String?) {
        if (!running || userStopped) return
        val current = webSocket
        if (source != null && current != null && current !== source) return

        webSocket = null
        connected = false
        mainHandler.removeCallbacks(heartbeatRunnable)
        StreamState.onReconnecting()

        if (!disconnectNotified) {
            disconnectNotified = true
            vibrateDisconnect()
        }

        if (reconnectScheduled) return
        reconnectScheduled = true
        val delay = minOf(1_000L shl reconnectAttempt.coerceAtMost(3), 8_000L)
        reconnectAttempt = (reconnectAttempt + 1).coerceAtMost(3)
        Log.d(TAG, "Reconnect in ${delay}ms (${reason.orEmpty()})")
        mainHandler.postDelayed(reconnectRunnable, delay)
    }

    private fun startAudio() {
        capturing = true
        val generation = ++captureGeneration
        audioThread = Thread({
            android.os.Process.setThreadPriority(android.os.Process.THREAD_PRIORITY_URGENT_AUDIO)
            audioLoop(generation)
        }, "frp-mic-capture").apply { start() }
    }

    @SuppressLint("MissingPermission")
    private fun audioLoop(generation: Int) {
        var recorder: AudioRecord? = null
        var noiseSuppressor: NoiseSuppressor? = null
        var automaticGainControl: AutomaticGainControl? = null

        try {
            val audioSource = if (sourceMode == "raw") {
                MediaRecorder.AudioSource.MIC
            } else {
                MediaRecorder.AudioSource.VOICE_COMMUNICATION
            }

            val minBuffer = AudioRecord.getMinBufferSize(
                FrameProtocol.SAMPLE_RATE,
                android.media.AudioFormat.CHANNEL_IN_MONO,
                android.media.AudioFormat.ENCODING_PCM_16BIT
            )
            if (minBuffer <= 0) {
                throw IllegalStateException("Invalid AudioRecord buffer size: $minBuffer")
            }

            val bufferSize = maxOf(minBuffer, FrameProtocol.SAMPLE_COUNT * 2 * 8)
            recorder = AudioRecord(
                audioSource,
                FrameProtocol.SAMPLE_RATE,
                android.media.AudioFormat.CHANNEL_IN_MONO,
                android.media.AudioFormat.ENCODING_PCM_16BIT,
                bufferSize
            )

            if (recorder.state != AudioRecord.STATE_INITIALIZED) {
                throw IllegalStateException("AudioRecord initialization failed")
            }
            activeRecorder = recorder

            try {
                noiseSuppressor = NoiseSuppressor.create(recorder.audioSessionId)
                noiseSuppressor?.enabled = true
            } catch (t: Throwable) {
                Log.d(TAG, "NoiseSuppressor unavailable", t)
            }

            try {
                automaticGainControl = AutomaticGainControl.create(recorder.audioSessionId)
                automaticGainControl?.enabled = true
            } catch (t: Throwable) {
                Log.d(TAG, "AutomaticGainControl unavailable", t)
            }

            recorder.startRecording()
            if (recorder.recordingState != AudioRecord.RECORDSTATE_RECORDING) {
                throw IllegalStateException("AudioRecord did not start")
            }

            val samples = ShortArray(FrameProtocol.SAMPLE_COUNT)
            while (isCapturing(generation)) {
                var filled = 0
                while (filled < samples.size && isCapturing(generation)) {
                    val read = recorder.read(
                        samples,
                        filled,
                        samples.size - filled,
                        AudioRecord.READ_BLOCKING
                    )
                    if (read > 0) {
                        filled += read
                    } else if (read == 0) {
                        Thread.sleep(2L)
                    } else {
                        throw IllegalStateException("AudioRecord.read returned $read")
                    }
                }

                if (filled == samples.size && isCapturing(generation)) {
                    processFrame(samples)
                }
            }
        } catch (t: Throwable) {
            if (isCapturing(generation)) {
                Log.e(TAG, "Audio capture failed", t)
                mainHandler.post {
                    if (running && !userStopped) {
                        StreamState.onError("麦克风异常")
                        Toast.makeText(
                            this@MicStreamService,
                            R.string.notification_error,
                            Toast.LENGTH_LONG
                        ).show()
                        stopSession()
                    }
                }
            }
        } finally {
            try {
                noiseSuppressor?.release()
            } catch (_: Throwable) {
            }
            try {
                automaticGainControl?.release()
            } catch (_: Throwable) {
            }
            try {
                if (recorder?.recordingState == AudioRecord.RECORDSTATE_RECORDING) {
                    recorder.stop()
                }
            } catch (_: Throwable) {
            }
            try {
                recorder?.release()
            } catch (_: Throwable) {
            }
            if (activeRecorder === recorder) {
                activeRecorder = null
            }
        }
    }

    private fun isCapturing(generation: Int): Boolean {
        return capturing && generation == captureGeneration
    }

    private fun processFrame(samples: ShortArray) {
        var sum = 0.0
        for (sample in samples) {
            val value = sample.toDouble()
            sum += value * value
        }
        val rms = sqrt(sum / samples.size) / 32768.0
        StreamState.updateRms(rms.toFloat())

        val socket = webSocket
        if (!connected || socket == null) {
            sequence++
            return
        }

        val queuedBytes = try {
            socket.queueSize()
        } catch (_: Throwable) {
            sequence++
            return
        }
        val bytesPerSecond = if (codec == "pcm") 32_000L else 8_000L
        val queuedMs = queuedBytes * 1_000L / bytesPerSecond
        if (queuedMs > 400L) {
            sequence++
            return
        }

        val frame = try {
            if (codec == "pcm") {
                FrameProtocol.pcmFrame(samples, sequence)
            } else {
                ImaAdpcmEncoder.encodeFrame(samples, sequence)
            }
        } catch (_: Throwable) {
            sequence++
            return
        }
        sequence++
        try {
            socket.send(ByteString.of(*frame))
        } catch (_: Throwable) {
        }
    }

    private fun acquireWakeLock() {
        if (wakeLock?.isHeld == true) return
        try {
            val powerManager = getSystemService(PowerManager::class.java)
            wakeLock = powerManager.newWakeLock(
                PowerManager.PARTIAL_WAKE_LOCK,
                "FrpVoiceMic::MicStream"
            ).apply {
                setReferenceCounted(false)
                acquire()
            }
        } catch (t: Throwable) {
            Log.w(TAG, "WakeLock acquisition failed", t)
        }
    }

    private fun releaseWakeLock() {
        try {
            wakeLock?.let {
                if (it.isHeld) it.release()
            }
        } catch (_: Throwable) {
        } finally {
            wakeLock = null
        }
    }

    private fun vibrateDisconnect() {
        try {
            val vibrator = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                val manager = getSystemService(VIBRATOR_MANAGER_SERVICE) as? VibratorManager
                manager?.defaultVibrator
            } else {
                @Suppress("DEPRECATION")
                getSystemService(VIBRATOR_SERVICE) as? Vibrator
            } ?: return

            if (!vibrator.hasVibrator()) return
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                vibrator.vibrate(
                    VibrationEffect.createOneShot(
                        120L,
                        VibrationEffect.DEFAULT_AMPLITUDE
                    )
                )
            } else {
                @Suppress("DEPRECATION")
                vibrator.vibrate(120L)
            }
        } catch (_: Throwable) {
        }
    }

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val channel = NotificationChannel(
            CHANNEL_ID,
            getString(R.string.notification_channel),
            NotificationManager.IMPORTANCE_LOW
        ).apply {
            description = getString(R.string.notification_channel_desc)
            setShowBadge(false)
            lockscreenVisibility = Notification.VISIBILITY_PUBLIC
        }
        notificationManager.createNotificationChannel(channel)
    }

    private fun startForegroundCompat(text: String) {
        val notification = buildNotification(text)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            startForeground(
                NOTIF_ID,
                notification,
                ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE
            )
        } else {
            startForeground(NOTIF_ID, notification)
        }
    }

    private fun buildNotification(text: String): Notification {
        val openIntent = PendingIntent.getActivity(
            this,
            0,
            Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val stopIntent = PendingIntent.getService(
            this,
            1,
            Intent(this, MicStreamService::class.java).setAction(ACTION_STOP),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_stat_mic)
            .setContentTitle(getString(R.string.notification_title))
            .setContentText(text)
            .setContentIntent(openIntent)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setCategory(NotificationCompat.CATEGORY_SERVICE)
            .setPriority(NotificationCompat.PRIORITY_LOW)
            .setForegroundServiceBehavior(NotificationCompat.FOREGROUND_SERVICE_IMMEDIATE)
            .addAction(R.drawable.ic_stat_stop, getString(R.string.notification_stop), stopIntent)
            .build()
    }

    private fun notificationText(): String {
        val snapshot = StreamState.snapshot()
        return when (snapshot.phase) {
            StreamPhase.STREAMING -> {
                val rtt = if (snapshot.rttMs >= 0) "${snapshot.rttMs} ms" else "-- ms"
                val sink = snapshot.sink.ifBlank { "--" }
                "正在传音 · 延迟 $rtt · 输出 $sink"
            }
            StreamPhase.RECONNECTING -> getString(R.string.notification_reconnecting)
            StreamPhase.ERROR -> getString(R.string.notification_error)
            else -> getString(R.string.notification_connecting)
        }
    }

    companion object {
        private const val TAG = "MicStreamService"
        private const val CHANNEL_ID = "frp_voice_mic"
        private const val NOTIF_ID = 1001

        const val ACTION_START = "com.frpvoicemic.app.action.START"
        const val ACTION_STOP = "com.frpvoicemic.app.action.STOP"
        const val EXTRA_SERVER = "server"
        const val EXTRA_TOKEN = "token"
        const val EXTRA_CODEC = "codec"
        const val EXTRA_SOURCE = "source"

        fun startIntent(
            context: Context,
            server: String,
            token: String,
            codec: String,
            source: String
        ): Intent {
            return Intent(context, MicStreamService::class.java).apply {
                action = ACTION_START
                putExtra(EXTRA_SERVER, server)
                putExtra(EXTRA_TOKEN, token)
                putExtra(EXTRA_CODEC, codec)
                putExtra(EXTRA_SOURCE, source)
            }
        }

        fun stopIntent(context: Context): Intent {
            return Intent(context, MicStreamService::class.java).setAction(ACTION_STOP)
        }
    }
}
