package com.ticketbot.assistant.engine

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

object ServiceBridge {
    private const val MAX_LOGS = 60
    private val _snapshot = MutableStateFlow(GrabUiSnapshot())
    val snapshot: StateFlow<GrabUiSnapshot> = _snapshot.asStateFlow()
    private val logs = ArrayDeque<String>()
    private val timeFmt = SimpleDateFormat("HH:mm:ss.SSS", Locale.CHINA)

    var onToggleRequest: (() -> Unit)? = null

    @Synchronized
    fun appendLog(msg: String) {
        val line = "[${timeFmt.format(Date())}] $msg"
        if (logs.size >= MAX_LOGS) logs.removeFirst()
        logs.addLast(line)
        _snapshot.value = _snapshot.value.copy(logs = logs.toList())
    }

    @Synchronized
    fun updateState(
        state: GrabState,
        running: Boolean,
        elapsedMs: Long,
        hint: String,
        riskCount: Int,
        serviceConnected: Boolean,
    ) {
        _snapshot.value = _snapshot.value.copy(
            state = state,
            running = running,
            elapsedMs = elapsedMs,
            hint = hint,
            riskCount = riskCount,
            serviceConnected = serviceConnected,
            logs = logs.toList(),
        )
    }

    @Synchronized
    fun setServiceConnected(connected: Boolean) {
        _snapshot.value = _snapshot.value.copy(serviceConnected = connected)
    }
}
