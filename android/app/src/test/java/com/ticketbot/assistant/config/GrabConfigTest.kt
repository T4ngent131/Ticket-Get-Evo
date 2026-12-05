package com.ticketbot.assistant.config

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Test

class GrabConfigTest {
    @Test
    fun parsesIndicesAndClampsSafetyBounds() {
        assertEquals(listOf(1, 4, 2), GrabConfigParser.parseIndices("1, 4, 1, 0, -2, 2"))
        assertEquals(listOf("谭聪宜", "张三"), GrabConfigParser.parseNames("谭聪宜，张三, 谭聪宜"))

        val clamped = GrabConfig(earlyMs = 900, retryIntervalMs = 50, quantity = 6).clamped()
        assertEquals(500, clamped.earlyMs)
        assertEquals(300, clamped.retryIntervalMs)
        assertEquals(4, clamped.quantity)
    }

    @Test
    fun validatesViewerCountMatchesQuantity() {
        val bad = GrabConfig(sessionIndices = listOf(1), priceIndices = listOf(1), viewers = listOf("张三"), quantity = 2)
        assertNotNull(GrabConfigParser.validate(bad))

        val ok = bad.copy(viewers = listOf("张三", "李四"))
        assertNull(GrabConfigParser.validate(ok))
    }
}
