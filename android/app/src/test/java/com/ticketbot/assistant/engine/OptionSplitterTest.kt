package com.ticketbot.assistant.engine

import com.ticketbot.assistant.config.DamaiSelectors
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class OptionSplitterTest {
    @Test
    fun splitsSharedDamaiPerformItemsByPriceHeaderAndReadingOrder() {
        val nodes = listOf(
            UiNodeInfo(text = "场次", left = 40, top = 500, right = 200, bottom = 540),
            UiNodeInfo(id = DamaiSelectors.OPTION_ITEM_ID, left = 40, top = 560, right = 500, bottom = 660, enabled = true),
            UiNodeInfo(text = "票档", left = 40, top = 720, right = 200, bottom = 760),
            UiNodeInfo(id = DamaiSelectors.OPTION_ITEM_ID, left = 360, top = 780, right = 660, bottom = 880, enabled = true, subtreeText = "688元"),
            UiNodeInfo(id = DamaiSelectors.OPTION_ITEM_ID, left = 40, top = 780, right = 340, bottom = 880, enabled = true, subtreeText = "488元 缺货登记"),
            UiNodeInfo(id = DamaiSelectors.OPTION_ITEM_ID, left = 40, top = 900, right = 340, bottom = 1000, enabled = true, subtreeText = "1088元"),
        )
        val sessions = OptionSplitter.splitOptions(nodes, DamaiSelectors.OPTION_ITEM_ID, OptionKind.SESSION)
        val prices = OptionSplitter.splitOptions(nodes, DamaiSelectors.OPTION_ITEM_ID, OptionKind.PRICE)

        assertEquals(1, sessions.size)
        assertEquals(1, sessions[0].index)
        assertEquals(3, prices.size)
        assertEquals(listOf(40, 360, 40), prices.map { it.node.left })
        assertFalse(OptionSplitter.isOptionAvailable(prices[0]))
        assertTrue(OptionSplitter.isOptionAvailable(prices[1]))
        assertTrue(OptionSplitter.isOptionAvailable(prices[2]))
    }
}
