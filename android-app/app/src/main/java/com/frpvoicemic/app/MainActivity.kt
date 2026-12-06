package com.frpvoicemic.app

import android.Manifest
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.content.SharedPreferences
import android.content.pm.PackageManager
import android.content.res.ColorStateList
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.widget.RadioButton
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import com.frpvoicemic.app.databinding.ActivityMainBinding
import com.frpvoicemic.app.service.MicStreamService
import com.frpvoicemic.app.service.StreamPhase
import com.frpvoicemic.app.service.StreamState

class MainActivity : AppCompatActivity() {

    private lateinit var binding: ActivityMainBinding
    private lateinit var preferences: SharedPreferences
    private var currentPreset = PRESET_PUBLIC

    private val uiHandler = Handler(Looper.getMainLooper())
    private val uiTick = object : Runnable {
        override fun run() {
            renderState()
            uiHandler.postDelayed(this, 250L)
        }
    }

    private val permissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) {
        if (hasRecordPermission()) {
            launchStreaming()
        } else {
            Toast.makeText(this, R.string.toast_need_record, Toast.LENGTH_LONG).show()
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        binding = ActivityMainBinding.inflate(layoutInflater)
        setContentView(binding.root)

        preferences = getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
        currentPreset = preferences.getString(KEY_PRESET, PRESET_PUBLIC) ?: PRESET_PUBLIC

        setupPresetTabs()
        binding.presetGroup.check(
            if (currentPreset == PRESET_LAN) R.id.btnLan else R.id.btnPublic
        )
        loadCurrentPreset()

        val codecId = preferences.getInt(KEY_CODEC, R.id.rbAdpcm)
        binding.codecGroup.check(
            if (codecId == R.id.rbPcm) R.id.rbPcm else R.id.rbAdpcm
        )
        val sourceId = preferences.getInt(KEY_SOURCE, R.id.rbVoice)
        binding.sourceGroup.check(
            if (sourceId == R.id.rbRaw) R.id.rbRaw else R.id.rbVoice
        )

        binding.btnStream.setOnClickListener { onStreamButtonClicked() }
        binding.btnBattery.setOnClickListener { openBatterySettings() }
    }

    override fun onResume() {
        super.onResume()
        uiHandler.removeCallbacks(uiTick)
        uiHandler.post(uiTick)
    }

    override fun onPause() {
        saveCurrentPreset()
        uiHandler.removeCallbacks(uiTick)
        super.onPause()
    }

    private fun setupPresetTabs() {
        binding.presetGroup.addOnButtonCheckedListener { _, checkedId, isChecked ->
            if (!isChecked) return@addOnButtonCheckedListener
            val nextPreset = if (checkedId == R.id.btnLan) PRESET_LAN else PRESET_PUBLIC
            if (nextPreset == currentPreset) return@addOnButtonCheckedListener

            saveCurrentPreset()
            currentPreset = nextPreset
            preferences.edit().putString(KEY_PRESET, currentPreset).apply()
            loadCurrentPreset()
        }
    }

    private fun loadCurrentPreset() {
        val suffix = if (currentPreset == PRESET_LAN) "lan" else "public"
        binding.etServer.setText(preferences.getString("server_$suffix", "").orEmpty())
        binding.etToken.setText(preferences.getString("token_$suffix", "").orEmpty())
    }

    private fun saveCurrentPreset() {
        if (!::binding.isInitialized) return
        val suffix = if (currentPreset == PRESET_LAN) "lan" else "public"
        preferences.edit()
            .putString("server_$suffix", binding.etServer.text?.toString().orEmpty())
            .putString("token_$suffix", binding.etToken.text?.toString().orEmpty())
            .putInt(KEY_CODEC, binding.codecGroup.checkedRadioButtonId)
            .putInt(KEY_SOURCE, binding.sourceGroup.checkedRadioButtonId)
            .apply()
    }

    private fun onStreamButtonClicked() {
        if (StreamState.snapshot().active) {
            startService(MicStreamService.stopIntent(this))
            return
        }

        if (binding.etServer.text.isNullOrBlank()) {
            Toast.makeText(this, R.string.toast_need_server, Toast.LENGTH_SHORT).show()
            return
        }

        saveCurrentPreset()

        if (!hasRecordPermission()) {
            permissionLauncher.launch(missingPermissions())
            return
        }

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU && !hasNotificationPermission()) {
            permissionLauncher.launch(arrayOf(Manifest.permission.POST_NOTIFICATIONS))
            return
        }

        launchStreaming()
    }

    private fun launchStreaming() {
        val server = binding.etServer.text?.toString()?.trim().orEmpty()
        if (server.isEmpty()) {
            Toast.makeText(this, R.string.toast_need_server, Toast.LENGTH_SHORT).show()
            return
        }

        saveCurrentPreset()
        val intent = MicStreamService.startIntent(
            this,
            server,
            binding.etToken.text?.toString().orEmpty(),
            selectedCodec(),
            selectedSource()
        )
        ContextCompat.startForegroundService(this, intent)
    }

    private fun missingPermissions(): Array<String> {
        val permissions = mutableListOf<String>()
        if (!hasRecordPermission()) {
            permissions.add(Manifest.permission.RECORD_AUDIO)
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU && !hasNotificationPermission()) {
            permissions.add(Manifest.permission.POST_NOTIFICATIONS)
        }
        return permissions.toTypedArray()
    }

    private fun hasRecordPermission(): Boolean {
        return ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) ==
            PackageManager.PERMISSION_GRANTED
    }

    private fun hasNotificationPermission(): Boolean {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) return true
        return ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) ==
            PackageManager.PERMISSION_GRANTED
    }

    private fun selectedCodec(): String {
        return if (binding.codecGroup.checkedRadioButtonId == R.id.rbPcm) "pcm" else "adpcm"
    }

    private fun selectedSource(): String {
        return if (binding.sourceGroup.checkedRadioButtonId == R.id.rbRaw) "raw" else "voice"
    }

    private fun renderState() {
        val snapshot = StreamState.snapshot()
        val active = snapshot.active

        val statusText = when {
            !active -> getString(R.string.status_idle)
            snapshot.phase == StreamPhase.CONNECTING -> getString(R.string.status_connecting)
            snapshot.phase == StreamPhase.STREAMING -> getString(R.string.status_streaming)
            snapshot.phase == StreamPhase.RECONNECTING -> getString(R.string.status_reconnecting)
            snapshot.phase == StreamPhase.ERROR -> getString(R.string.status_reconnecting)
            else -> getString(R.string.status_idle)
        }
        binding.tvStatus.text = statusText

        val statusColor = when {
            !active -> R.color.status_idle
            snapshot.phase == StreamPhase.STREAMING -> R.color.status_streaming
            snapshot.phase == StreamPhase.RECONNECTING -> R.color.status_connecting
            snapshot.phase == StreamPhase.ERROR -> R.color.status_error
            else -> R.color.status_connecting
        }
        binding.statusDot.setTextColor(ContextCompat.getColor(this, statusColor))

        binding.tvRtt.text = if (active && snapshot.rttMs >= 0) {
            "${snapshot.rttMs} ms"
        } else {
            getString(R.string.rtt_placeholder)
        }
        binding.tvSink.text = if (active && snapshot.sink.isNotBlank()) {
            "电脑输出：${snapshot.sink}"
        } else {
            getString(R.string.sink_placeholder)
        }

        val volume = if (active) {
            (snapshot.rms * 350f * 100f).toInt().coerceIn(0, 100)
        } else {
            0
        }
        binding.volumeBar.progress = volume

        binding.btnStream.text = getString(
            if (active) R.string.stop_stream else R.string.start_stream
        )
        binding.btnStream.backgroundTintList = ColorStateList.valueOf(
            ContextCompat.getColor(
                this,
                if (active) R.color.stop_red else R.color.start_green
            )
        )

        binding.tvHint.text = when {
            !active -> getString(R.string.hint)
            snapshot.phase == StreamPhase.RECONNECTING -> getString(R.string.hint_reconnecting)
            snapshot.phase == StreamPhase.STREAMING -> getString(R.string.hint_streaming)
            else -> getString(R.string.notification_connecting)
        }

        val editable = !active
        binding.etServer.isEnabled = editable
        binding.etToken.isEnabled = editable
        binding.btnPublic.isEnabled = editable
        binding.btnLan.isEnabled = editable
        findViewById<RadioButton>(R.id.rbAdpcm).isEnabled = editable
        findViewById<RadioButton>(R.id.rbPcm).isEnabled = editable
        findViewById<RadioButton>(R.id.rbVoice).isEnabled = editable
        findViewById<RadioButton>(R.id.rbRaw).isEnabled = editable
    }

    private fun openBatterySettings() {
        try {
            startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
        } catch (_: ActivityNotFoundException) {
            try {
                startActivity(
                    Intent(
                        Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                        Uri.parse("package:$packageName")
                    )
                )
            } catch (_: ActivityNotFoundException) {
                Toast.makeText(
                    this,
                    R.string.toast_battery_unavailable,
                    Toast.LENGTH_LONG
                ).show()
            }
        }
    }

    companion object {
        private const val PREFS_NAME = "frp_voice_mic"
        private const val KEY_PRESET = "preset"
        private const val KEY_CODEC = "codec"
        private const val KEY_SOURCE = "source"
        private const val PRESET_PUBLIC = "public"
        private const val PRESET_LAN = "lan"
    }
}
