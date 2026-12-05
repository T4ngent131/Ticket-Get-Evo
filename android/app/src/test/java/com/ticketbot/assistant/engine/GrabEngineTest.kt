package com.ticketbot.assistant.engine

import com.ticketbot.assistant.config.DamaiSelectors
import com.ticketbot.assistant.config.GrabConfig
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

private class FakeActions(private val frames: MutableList<PageFrame>) : EngineActions {
    val clicked = ArrayList<String>()
    var timeMs = 1000L
    var alertedSuccess = false
    var alertedTakeover = false

    override fun dumpSnapshot(): PageFrame? {
        return if (frames.size > 1) frames.removeAt(0) else frames.firstOrNull()
    }

    override fun clickNode(node: UiNodeInfo): Boolean {
        clicked.add(node.id.ifBlank { node.label })
        return true
    }

    override fun alertSuccess() {
        alertedSuccess = true
    }

    override fun alertTakeover() {
        alertedTakeover = true
    }

    override fun nowMs(): Long = timeMs

    override fun log(msg: String) {}
}

class GrabEngineTest {
    @Test
    fun fullFlowSkipsSoldOutPriceAndStopsAtAlipayPackage() {
        val detailFrame = PageFrame(
            DamaiSelectors.PACKAGE_DAMAI,
            listOf(UiNodeInfo(id = DamaiSelectors.BUY_BUTTON_ID, text = "立即预订", left = 10, top = 10, right = 100, bottom = 50)),
        )
        val skuFrame = PageFrame(
            DamaiSelectors.PACKAGE_DAMAI,
            listOf(
                UiNodeInfo(text = "场次", left = 10, top = 100, right = 100, bottom = 130),
                UiNodeInfo(id = DamaiSelectors.OPTION_ITEM_ID, left = 10, top = 150, right = 300, bottom = 220),
                UiNodeInfo(text = "票档", left = 10, top = 260, right = 100, bottom = 290),
                UiNodeInfo(id = DamaiSelectors.OPTION_ITEM_ID, left = 10, top = 310, right = 200, bottom = 380, subtreeText = "488元 缺货登记"),
                UiNodeInfo(id = DamaiSelectors.OPTION_ITEM_ID, left = 220, top = 310, right = 420, bottom = 380, subtreeText = "1088元"),
                UiNodeInfo(id = DamaiSelectors.CONFIRM_BUTTON_ID, text = "确定", left = 10, top = 500, right = 300, bottom = 560),
            ),
        )
        val orderFrame = PageFrame(
            DamaiSelectors.PACKAGE_DAMAI,
            listOf(
                UiNodeInfo(text = "实名观演人", left = 10, top = 100, right = 200, bottom = 140),
                UiNodeInfo(text = "谭聪宜", left = 10, top = 160, right = 200, bottom = 200),
                UiNodeInfo(id = DamaiSelectors.VIEWER_CHECKBOX_ID, checked = true, left = 300, top = 160, right = 340, bottom = 200),
                UiNodeInfo(text = "立即提交", left = 200, top = 500, right = 400, bottom = 560),
            ),
        )
        val alipayFrame = PageFrame("com.eg.android.AlipayGphone", emptyList())

        val actions = FakeActions(mutableListOf(detailFrame, skuFrame, skuFrame, skuFrame, skuFrame, orderFrame, orderFrame, alipayFrame))
        val cfg = GrabConfig(sessionIndices = listOf(1), priceIndices = listOf(1, 2), viewers = listOf("谭聪宜"), quantity = 1)
        val engine = GrabEngine(actions, cfg)

        engine.startBuyingNow()
        while (!engine.state.isTerminal) {
            actions.timeMs += 50L
            engine.onTickOrEvent()
        }

        assertEquals(GrabState.SUCCESS, engine.state)
        assertTrue(actions.alertedSuccess)
        assertTrue(actions.clicked.contains("立即提交"))
    }
}
