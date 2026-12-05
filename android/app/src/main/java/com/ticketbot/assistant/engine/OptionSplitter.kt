package com.ticketbot.assistant.engine

import kotlin.math.max
import kotlin.math.roundToInt

object OptionSplitter {
    private val UNAVAILABLE_KEYWORDS = listOf("缺货登记", "暂时无票", "已售罄", "无票")

    fun splitOptions(
        nodes: List<UiNodeInfo>,
        itemId: String,
        kind: OptionKind,
    ): List<OptionBox> {
        var candidates = nodes.filter { it.id == itemId && it.width > 0 && it.height > 0 }
        if (candidates.isEmpty()) return emptyList()

        var splitY: Int? = null
        val priceHeader = nodes.firstOrNull {
            val t = it.text.trim()
            t == "票档" || (t.startsWith("票档") && !t.contains("说明"))
        }
        if (priceHeader != null && priceHeader.height > 0) {
            splitY = priceHeader.top
        } else if (candidates.size >= 2) {
            val byY = candidates.sortedWith(compareBy<UiNodeInfo> { it.top }.thenBy { it.left })
            val heights = byY.map { it.height }.sorted()
            val medianH = heights[heights.size / 2]
            val minGap = max(40, (medianH * 0.9f).toInt())
            var bestGap = 0
            for (i in 0 until byY.size - 1) {
                val gap = byY[i + 1].top - byY[i].bottom
                if (gap > bestGap && gap > minGap) {
                    bestGap = gap
                    splitY = (byY[i].bottom + byY[i + 1].top) / 2
                }
            }
        }

        candidates = if (splitY != null) {
            when (kind) {
                OptionKind.SESSION -> candidates.filter { it.cy < splitY }
                OptionKind.PRICE -> candidates.filter { it.cy > splitY }
            }
        } else {
            if (kind == OptionKind.PRICE) emptyList() else candidates
        }

        if (candidates.isEmpty()) return emptyList()
        val heights = candidates.map { it.height }.sorted()
        val medianH = heights[heights.size / 2]
        val rowUnit = max(24, (medianH * 0.6f).toInt())
        val ordered = candidates.sortedWith(
            compareBy<UiNodeInfo> { (it.cy.toFloat() / rowUnit).roundToInt() }.thenBy { it.left }
        )
        return ordered.mapIndexed { idx, node -> OptionBox(index = idx + 1, node = node) }
    }

    fun isOptionAvailable(box: OptionBox): Boolean {
        val node = box.node
        if (!node.enabled) return false
        val combined = "${node.text} ${node.desc} ${node.subtreeText}"
        return UNAVAILABLE_KEYWORDS.none { combined.contains(it) }
    }
}
