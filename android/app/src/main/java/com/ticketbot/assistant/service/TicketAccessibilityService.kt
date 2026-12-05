package com.ticketbot.assistant.service

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.content.Context
import android.graphics.Path
import android.graphics.Rect
import android.os.Build
import android.os.SystemClock
import android.os.VibrationEffect
import android.os.Vibrator
import android.os.VibratorManager
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import com.ticketbot.assistant.config.ConfigStore
import com.ticketbot.assistant.config.GrabConfigParser
import com.ticketbot.assistant.engine.EngineActions
import com.ticketbot.assistant.engine.GrabEngine
import com.ticketbot.assistant.engine.GrabState
import com.ticketbot.assistant.engine.PageFrame
import com.ticketbot.assistant.engine.ServiceBridge
import com.ticketbot.assistant.engine.UiNodeInfo
import com.ticketbot.assistant.overlay.OverlayController
import com.ticketbot.assistant.time.NtpClock
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

class TicketAccessibilityService : AccessibilityService(), EngineActions {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private var overlay: OverlayController? = null
    private var engine: GrabEngine? = null
    private var runJob: Job? = null
    private var lastEventAt: Long = 0L
    private val clock = NtpClock()

    override fun onServiceConnected() {
        super.onServiceConnected()
        instance = this
        ServiceBridge.setServiceConnected(true)
        ServiceBridge.appendLog("无障碍服务已连接")
        ServiceBridge.onToggleRequest = { toggleStartStop() }
        overlay = OverlayController(this)
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) {
        val eng = engine ?: return
        if (eng.state.isTerminal || eng.state == GrabState.WAITING) return
        val now = SystemClock.elapsedRealtime()
        if (now - lastEventAt < 18L) return
        lastEventAt = now
        eng.onTickOrEvent()
        syncBridge()
    }

    override fun onInterrupt() {
        stopGrab("无障碍服务被中断")
    }

    override fun onDestroy() {
        stopGrab("服务已销毁")
        overlay?.hide()
        overlay = null
        ServiceBridge.setServiceConnected(false)
        ServiceBridge.onToggleRequest = null
        instance = null
        scope.cancel()
        super.onDestroy()
    }

    fun showOverlay() {
        overlay?.show()
    }

    fun hideOverlay() {
        overlay?.hide()
    }

    fun toggleStartStop() {
        val eng = engine
        if (eng != null && !eng.state.isTerminal) {
            stopGrab("用户手动停止")
        } else {
            startGrab()
        }
    }

    fun startGrab() {
        val cfg = ConfigStore(this).load()
        val err = GrabConfigParser.validate(cfg)
        if (err != null) {
            ServiceBridge.appendLog("配置校验失败：$err")
            return
        }
        runJob?.cancel()
        val eng = GrabEngine(this, cfg)
        engine = eng
        ServiceBridge.appendLog("启动任务：场次=${cfg.sessionIndices} 票档=${cfg.priceIndices}")

        runJob = scope.launch {
            val saleTs = GrabConfigParser.parseSaleTimeMillis(cfg.saleTimeText)
            if (saleTs != null) {
                val synced = kotlinx.coroutines.withContext(Dispatchers.IO) { clock.sync() }
                if (synced != null) {
                    ServiceBridge.appendLog("NTP 校时完成(${synced.server}, 偏差${synced.offsetMs}ms)")
                }
                val targetTs = saleTs - cfg.earlyMs
                val nowTs = clock.syncedNowMillis()
                if (nowTs < targetTs) {
                    eng.setWaiting("等待开票…")
                    syncBridge()
                    while (isActive && clock.syncedNowMillis() < targetTs - 35L) {
                        val rem = targetTs - clock.syncedNowMillis()
                        delay(rem.coerceAtMost(200L).coerceAtLeast(10L))
                    }
                    while (isActive && clock.syncedNowMillis() < targetTs) {
                        // 最后 35ms 高精度自旋
                    }
                }
            }

            eng.startBuyingNow()
            syncBridge()
            eng.onTickOrEvent()
            syncBridge()

            while (isActive && !eng.state.isTerminal) {
                delay(45L)
                eng.onTickOrEvent()
                syncBridge()
            }
        }
    }

    fun stopGrab(reason: String = "已停止") {
        runJob?.cancel()
        runJob = null
        engine?.stop(reason)
        syncBridge()
    }

    private fun syncBridge() {
        val eng = engine ?: return
        val elapsed = if (eng.startedAtMs > 0L) (nowMs() - eng.startedAtMs).coerceAtLeast(0L) else 0L
        ServiceBridge.updateState(
            state = eng.state,
            running = !eng.state.isTerminal,
            elapsedMs = elapsed,
            hint = eng.lastHint,
            riskCount = eng.riskCount,
            serviceConnected = true,
        )
    }

    // ---------------- EngineActions ----------------
    override fun dumpSnapshot(): PageFrame? {
        val root = rootInActiveWindow ?: return null
        val pkg = root.packageName?.toString() ?: ""
        val list = ArrayList<UiNodeInfo>(64)
        collectNodes(root, list)
        return PageFrame(packageName = pkg, nodes = list)
    }

    private fun collectNodes(node: AccessibilityNodeInfo, out: MutableList<UiNodeInfo>): String {
        val rect = Rect()
        node.getBoundsInScreen(rect)
        val selfText = node.text?.toString()?.trim() ?: ""
        val selfDesc = node.contentDescription?.toString()?.trim() ?: ""
        val childText = StringBuilder()
        if (selfText.isNotEmpty()) childText.append(selfText).append(' ')
        if (selfDesc.isNotEmpty()) childText.append(selfDesc).append(' ')

        for (i in 0 until node.childCount) {
            val child = node.getChild(i) ?: continue
            val sub = collectNodes(child, out)
            if (sub.isNotEmpty()) childText.append(sub).append(' ')
            child.recycle()
        }

        out.add(
            UiNodeInfo(
                id = node.viewIdResourceName ?: "",
                text = selfText,
                desc = selfDesc,
                left = rect.left,
                top = rect.top,
                right = rect.right,
                bottom = rect.bottom,
                enabled = node.isEnabled,
                clickable = node.isClickable,
                checked = node.isChecked,
                subtreeText = childText.toString().trim(),
            )
        )
        return childText.toString().trim()
    }

    override fun clickNode(node: UiNodeInfo): Boolean {
        val root = rootInActiveWindow
        if (root != null) {
            val target = findMatchingNode(root, node)
            if (target != null) {
                var cur: AccessibilityNodeInfo? = target
                while (cur != null) {
                    if (cur.isClickable && cur.performAction(AccessibilityNodeInfo.ACTION_CLICK)) {
                        return true
                    }
                    cur = cur.parent
                }
            }
        }
        if (node.cx <= 0 || node.cy <= 0) return false
        val path = Path().apply { moveTo(node.cx.toFloat(), node.cy.toFloat()) }
        val gesture = GestureDescription.Builder()
            .addStroke(GestureDescription.StrokeDescription(path, 0L, 20L))
            .build()
        return dispatchGesture(gesture, null, null)
    }

    private fun findMatchingNode(root: AccessibilityNodeInfo, target: UiNodeInfo): AccessibilityNodeInfo? {
        val rect = Rect()
        root.getBoundsInScreen(rect)
        if (rect.left == target.left && rect.top == target.top && rect.right == target.right && rect.bottom == target.bottom) {
            return root
        }
        for (i in 0 until root.childCount) {
            val child = root.getChild(i) ?: continue
            val found = findMatchingNode(child, target)
            if (found != null) return found
        }
        return null
    }

    override fun alertSuccess() {
        vibrate(longArrayOf(0, 180, 100, 180, 100, 300))
    }

    override fun alertTakeover() {
        vibrate(longArrayOf(0, 300, 150, 300))
    }

    private fun vibrate(pattern: LongArray) {
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                val vm = getSystemService(Context.VIBRATOR_MANAGER_SERVICE) as? VibratorManager
                vm?.defaultVibrator?.vibrate(VibrationEffect.createWaveform(pattern, -1))
            } else {
                @Suppress("DEPRECATION")
                val v = getSystemService(Context.VIBRATOR_SERVICE) as? Vibrator
                v?.vibrate(VibrationEffect.createWaveform(pattern, -1))
            }
        } catch (_: Exception) {
        }
    }

    override fun nowMs(): Long = SystemClock.elapsedRealtime()

    override fun log(msg: String) {
        ServiceBridge.appendLog(msg)
    }

    companion object {
        @Volatile
        var instance: TicketAccessibilityService? = null
            private set
    }
}
