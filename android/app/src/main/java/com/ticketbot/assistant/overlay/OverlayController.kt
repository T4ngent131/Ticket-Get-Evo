package com.ticketbot.assistant.overlay

import android.content.Context
import android.graphics.PixelFormat
import android.provider.Settings
import android.view.Gravity
import android.view.LayoutInflater
import android.view.MotionEvent
import android.view.View
import android.view.WindowManager
import android.widget.Button
import android.widget.TextView
import com.ticketbot.assistant.R
import com.ticketbot.assistant.engine.ServiceBridge
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch

class OverlayController(private val context: Context) {
    private val wm = context.getSystemService(Context.WINDOW_SERVICE) as WindowManager
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private var rootView: View? = null
    private var observeJob: Job? = null

    fun show() {
        if (rootView != null) return
        if (!Settings.canDrawOverlays(context)) return

        val view = LayoutInflater.from(context).inflate(R.layout.overlay_control, null)
        val params = WindowManager.LayoutParams(
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE,
            PixelFormat.TRANSLUCENT,
        ).apply {
            gravity = Gravity.TOP or Gravity.START
            x = 40
            y = 220
        }

        val tvState = view.findViewById<TextView>(R.id.tv_overlay_state)
        val tvTimer = view.findViewById<TextView>(R.id.tv_overlay_timer)
        val btnToggle = view.findViewById<Button>(R.id.btn_overlay_toggle)
        val btnClose = view.findViewById<Button>(R.id.btn_overlay_close)

        btnToggle.setOnClickListener { ServiceBridge.onToggleRequest?.invoke() }
        btnClose.setOnClickListener { hide() }

        var downX = 0f
        var downY = 0f
        var startX = 0
        var startY = 0
        view.setOnTouchListener { _, event ->
            when (event.action) {
                MotionEvent.ACTION_DOWN -> {
                    downX = event.rawX
                    downY = event.rawY
                    startX = params.x
                    startY = params.y
                    true
                }
                MotionEvent.ACTION_MOVE -> {
                    params.x = startX + (event.rawX - downX).toInt()
                    params.y = startY + (event.rawY - downY).toInt()
                    wm.updateViewLayout(view, params)
                    true
                }
                else -> false
            }
        }

        wm.addView(view, params)
        rootView = view

        observeJob = scope.launch {
            ServiceBridge.snapshot.collect { snap ->
                tvState.text = snap.state.label
                tvTimer.text = "${snap.elapsedMs} ms"
                btnToggle.text = if (snap.running) "停止" else "开始"
            }
        }
    }

    fun hide() {
        observeJob?.cancel()
        observeJob = null
        val v = rootView ?: return
        try {
            wm.removeView(v)
        } catch (_: Exception) {
        }
        rootView = null
    }
}
