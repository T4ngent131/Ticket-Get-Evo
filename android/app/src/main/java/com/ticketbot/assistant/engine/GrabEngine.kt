package com.ticketbot.assistant.engine

import com.ticketbot.assistant.config.DamaiSelectors
import com.ticketbot.assistant.config.GrabConfig

interface EngineActions {
    fun dumpSnapshot(): PageFrame?
    fun clickNode(node: UiNodeInfo): Boolean
    fun alertSuccess()
    fun alertTakeover()
    fun nowMs(): Long
    fun log(msg: String)
}

class GrabEngine(
    private val actions: EngineActions,
    private val config: GrabConfig,
) {
    var state: GrabState = GrabState.IDLE
        private set
    var riskCount: Int = 0
        private set
    var startedAtMs: Long = 0L
        private set
    var lastHint: String = ""
        private set

    private var lastActionAtMs: Long = 0L
    private var sessionAttempts: Int = 0
    private var priceAttempts: Int = 0
    private var viewerWaitStartedMs: Long = 0L
    private var viewerReclicked: Boolean = false
    private var plusClicksDone: Int = 0
    private var submitClickedAtMs: Long = 0L

    fun startBuyingNow() {
        startedAtMs = actions.nowMs()
        riskCount = 0
        sessionAttempts = 0
        priceAttempts = 0
        viewerWaitStartedMs = 0L
        viewerReclicked = false
        plusClicksDone = 0
        submitClickedAtMs = 0L
        lastActionAtMs = 0L
        state = GrabState.BUYING
        lastHint = "开始抢票"
        actions.log("--> BUYING")
    }

    fun setWaiting(hint: String) {
        startedAtMs = actions.nowMs()
        state = GrabState.WAITING
        lastHint = hint
    }

    fun stop(reason: String = "用户已停止") {
        if (!state.isTerminal) {
            state = GrabState.STOPPED
            lastHint = reason
            actions.log("STOPPED: $reason")
        }
    }

    fun onTickOrEvent() {
        if (state.isTerminal || state == GrabState.WAITING) return
        val frame = actions.dumpSnapshot() ?: return
        val now = actions.nowMs()

        // 1. 付款页优先判定（包名或文字标记）
        if (frame.packageName in DamaiSelectors.PAYMENT_PACKAGES ||
            frame.containsAny(DamaiSelectors.PAYMENT_MARKERS) != null
        ) {
            state = GrabState.SUCCESS
            lastHint = "已到付款页，请立即手动付款"
            actions.log("SUCCESS (+${now - startedAtMs}ms)")
            actions.alertSuccess()
            return
        }

        // 2. 滑块/选座接管
        if (frame.containsAny(DamaiSelectors.SLIDER_MARKERS) != null) {
            enterTakeover("出现滑块/安全验证，请手动完成")
            return
        }
        if (frame.containsAny(DamaiSelectors.SEAT_MARKERS) != null) {
            enterTakeover("进入选座页，请手动选座")
            return
        }

        // 3. 风控累计
        val riskHit = frame.containsAny(DamaiSelectors.RISK_MARKERS)
        if (riskHit != null) {
            if (now - lastActionAtMs >= config.retryIntervalMs) {
                riskCount++
                lastActionAtMs = now
                actions.log("风控提示「$riskHit」($riskCount/3)")
                if (riskCount >= 3) {
                    state = GrabState.RISK_STOP
                    lastHint = "风控保护停机（命中 3 次）"
                    actions.alertTakeover()
                    return
                }
            }
            return
        }

        when (state) {
            GrabState.BUYING -> handleBuying(frame, now)
            GrabState.SELECT_SESSION -> handleSelectSession(frame, now)
            GrabState.SELECT_PRICE -> handleSelectPrice(frame, now)
            GrabState.CONFIRM -> handleConfirm(frame, now)
            GrabState.SELECT_VIEWER -> handleSelectViewer(frame, now)
            GrabState.SUBMIT -> handleSubmit(frame, now)
            else -> Unit
        }
    }

    private fun enterTakeover(hint: String) {
        state = GrabState.TAKEOVER
        lastHint = hint
        actions.log("TAKEOVER: $hint")
        actions.alertTakeover()
    }

    private fun isOnSkuPage(frame: PageFrame): Boolean {
        return frame.nodes.any { it.id == DamaiSelectors.CONFIRM_BUTTON_ID || it.id == DamaiSelectors.OPTION_ITEM_ID } ||
            frame.containsAny(listOf("票档", "场次")) != null
    }

    private fun isOnOrderPage(frame: PageFrame): Boolean {
        return frame.nodes.any { it.id == DamaiSelectors.VIEWER_CHECKBOX_ID } ||
            frame.containsAny(DamaiSelectors.VIEWER_SECTION_MARKERS) != null ||
            config.viewers.any { v -> frame.nodes.any { it.label.contains(v) } }
    }

    private fun handleBuying(frame: PageFrame, now: Long) {
        if (isOnOrderPage(frame)) {
            state = GrabState.SELECT_VIEWER
            viewerWaitStartedMs = now
            return
        }
        if (isOnSkuPage(frame)) {
            state = GrabState.SELECT_SESSION
            return
        }
        if (frame.containsAny(DamaiSelectors.SOLD_OUT_MARKERS) != null) {
            state = GrabState.SOLD_OUT
            lastHint = "详情页显示售罄/无票"
            actions.log("SOLD_OUT: 详情页无票")
            return
        }
        if (now - lastActionAtMs < config.retryIntervalMs) return
        if (frame.containsAny(DamaiSelectors.NOT_STARTED_MARKERS) != null) {
            lastActionAtMs = now
            lastHint = "尚未开售，等待按钮亮起…"
            return
        }
        val btn = frame.nodes.firstOrNull { it.id == DamaiSelectors.BUY_BUTTON_ID }
            ?: frame.nodes.firstOrNull { n -> DamaiSelectors.BUY_TEXTS.any { n.label.contains(it) } }
        if (btn != null && actions.clickNode(btn)) {
            lastActionAtMs = now
            lastHint = "已点击购票"
            actions.log("点击购票成功")
        }
    }

    private fun handleSelectSession(frame: PageFrame, now: Long) {
        if (isOnOrderPage(frame)) {
            state = GrabState.SELECT_VIEWER
            viewerWaitStartedMs = now
            return
        }
        val sessions = OptionSplitter.splitOptions(frame.nodes, DamaiSelectors.OPTION_ITEM_ID, OptionKind.SESSION)
        if (sessions.isEmpty()) {
            if (now - lastActionAtMs >= config.retryIntervalMs) {
                sessionAttempts++
                lastActionAtMs = now
                if (sessionAttempts >= 5) {
                    state = GrabState.SOLD_OUT
                    lastHint = "未检测到可选场次"
                }
            }
            return
        }

        val byIdx = sessions.associateBy { it.index }
        val candidates = if (config.fallback) config.sessionIndices else config.sessionIndices.take(1)
        var target = candidates.mapNotNull { byIdx[it] }.firstOrNull { OptionSplitter.isOptionAvailable(it) }
        if (target == null && sessions.size == 1 && OptionSplitter.isOptionAvailable(sessions[0])) {
            target = sessions[0]
        }
        if (target != null && actions.clickNode(target.node)) {
            actions.log("已选场次 #${target.index}")
            state = GrabState.SELECT_PRICE
            lastHint = "已选场次 #${target.index}"
            return
        }
        state = GrabState.SOLD_OUT
        lastHint = "目标场次不可选/已售罄"
        actions.log("SOLD_OUT: 目标场次不可选")
    }

    private fun handleSelectPrice(frame: PageFrame, now: Long) {
        if (isOnOrderPage(frame)) {
            state = GrabState.SELECT_VIEWER
            viewerWaitStartedMs = now
            return
        }
        val prices = OptionSplitter.splitOptions(frame.nodes, DamaiSelectors.OPTION_ITEM_ID, OptionKind.PRICE)
        if (prices.isEmpty()) {
            if (now - lastActionAtMs >= config.retryIntervalMs) {
                priceAttempts++
                lastActionAtMs = now
                if (priceAttempts >= 5) {
                    state = GrabState.SOLD_OUT
                    lastHint = "未检测到可选票档"
                }
            }
            return
        }

        val byIdx = prices.associateBy { it.index }
        val target = config.priceIndices.mapNotNull { byIdx[it] }.firstOrNull { OptionSplitter.isOptionAvailable(it) }
        if (target != null && actions.clickNode(target.node)) {
            actions.log("已选票档 #${target.index}")
            state = GrabState.CONFIRM
            plusClicksDone = 0
            lastHint = "已选票档 #${target.index}"
            return
        }
        state = GrabState.SOLD_OUT
        lastHint = "目标票档全部售罄/缺货登记"
        actions.log("SOLD_OUT: 目标票档无票")
    }

    private fun handleConfirm(frame: PageFrame, now: Long) {
        if (isOnOrderPage(frame)) {
            state = GrabState.SELECT_VIEWER
            viewerWaitStartedMs = now
            return
        }
        if (plusClicksDone < config.quantity - 1) {
            val plusBtn = frame.nodes.firstOrNull { n -> DamaiSelectors.QUANTITY_PLUS_TEXTS.any { n.label == it } }
            if (plusBtn == null || !actions.clickNode(plusBtn)) {
                enterTakeover("找不到数量 + 按钮，请人工调整张数")
                return
            }
            plusClicksDone++
            return
        }

        val confirmBtn = frame.nodes.firstOrNull { it.id == DamaiSelectors.CONFIRM_BUTTON_ID }
            ?: frame.nodes.firstOrNull { n -> DamaiSelectors.CONFIRM_TEXTS.any { n.label == it } }
        if (confirmBtn != null && actions.clickNode(confirmBtn)) {
            actions.log("已点击确定")
            state = GrabState.SELECT_VIEWER
            viewerWaitStartedMs = now
            viewerReclicked = false
            lastHint = "等待确认订单页…"
        }
    }

    private fun handleSelectViewer(frame: PageFrame, now: Long) {
        if (!isOnOrderPage(frame)) {
            if (viewerWaitStartedMs == 0L) viewerWaitStartedMs = now
            if (now - viewerWaitStartedMs > 800L && isOnSkuPage(frame)) {
                enterTakeover("点确定后仍停在选票页，请人工确认")
            }
            return
        }

        val checkboxes = frame.nodes.filter { it.id == DamaiSelectors.VIEWER_CHECKBOX_ID }
        val checkedCount = checkboxes.count { it.checked }
        if (checkboxes.isNotEmpty() && checkedCount == config.quantity) {
            actions.log("观演人已勾选 $checkedCount 人")
            state = GrabState.SUBMIT
            return
        }

        if (!viewerReclicked) {
            viewerReclicked = true
            var clickedAny = false
            for (name in config.viewers) {
                val node = frame.nodes.firstOrNull { it.label.contains(name) }
                if (node != null && actions.clickNode(node)) {
                    clickedAny = true
                }
            }
            if (clickedAny) {
                lastActionAtMs = now
                return
            }
        }

        if (now - lastActionAtMs < 150L) return
        val afterCount = frame.nodes.count { it.id == DamaiSelectors.VIEWER_CHECKBOX_ID && it.checked }
        if (afterCount == config.quantity) {
            actions.log("观演人勾选完成 $afterCount 人")
            state = GrabState.SUBMIT
        } else {
            enterTakeover("观演人勾选数量($afterCount)与张数(${config.quantity})不一致")
        }
    }

    private fun handleSubmit(frame: PageFrame, now: Long) {
        if (submitClickedAtMs > 0L) {
            if (now - submitClickedAtMs > 3000L) {
                enterTakeover("已点提交但未识别到付款页，请人工确认")
            }
            return
        }

        val checkboxes = frame.nodes.filter { it.id == DamaiSelectors.VIEWER_CHECKBOX_ID }
        if (checkboxes.isNotEmpty()) {
            val checkedCount = checkboxes.count { it.checked }
            if (checkedCount != config.quantity) {
                enterTakeover("提交前校验观演人数($checkedCount)与张数(${config.quantity})不一致")
                return
            }
        }

        val submitBtn = frame.nodes.firstOrNull { n -> DamaiSelectors.SUBMIT_TEXTS.any { n.label == it } }
        if (submitBtn != null && actions.clickNode(submitBtn)) {
            submitClickedAtMs = now
            lastHint = "已点立即提交，等待拉起付款…"
            actions.log("已点击立即提交")
        }
    }
}
