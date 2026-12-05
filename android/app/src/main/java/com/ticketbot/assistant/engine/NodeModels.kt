package com.ticketbot.assistant.engine

data class UiNodeInfo(
    val id: String = "",
    val text: String = "",
    val desc: String = "",
    val left: Int = 0,
    val top: Int = 0,
    val right: Int = 0,
    val bottom: Int = 0,
    val enabled: Boolean = true,
    val clickable: Boolean = false,
    val checked: Boolean = false,
    val subtreeText: String = "",
) {
    val cx: Int get() = (left + right) / 2
    val cy: Int get() = (top + bottom) / 2
    val width: Int get() = (right - left).coerceAtLeast(0)
    val height: Int get() = (bottom - top).coerceAtLeast(0)
    val label: String get() = text.ifBlank { desc }
}

data class PageFrame(
    val packageName: String,
    val nodes: List<UiNodeInfo>,
) {
    fun containsAny(keywords: List<String>): String? {
        for (kw in keywords) {
            if (kw.isBlank()) continue
            if (nodes.any { it.text.contains(kw) || it.desc.contains(kw) }) {
                return kw
            }
        }
        return null
    }
}

enum class OptionKind {
    SESSION,
    PRICE,
}

data class OptionBox(
    val index: Int,
    val node: UiNodeInfo,
)
