package com.ticketbot.assistant.config

import java.text.SimpleDateFormat
import java.util.Locale
import java.util.TimeZone

data class GrabConfig(
    val showName: String = "大麦抢票",
    val saleTimeText: String = "",
    val earlyMs: Int = 200,
    val sessionIndices: List<Int> = listOf(1),
    val priceIndices: List<Int> = listOf(1),
    val viewers: List<String> = emptyList(),
    val quantity: Int = 1,
    val fallback: Boolean = true,
    val retryIntervalMs: Int = 400,
) {
    fun clamped(): GrabConfig = copy(
        earlyMs = earlyMs.coerceIn(0, 500),
        quantity = quantity.coerceIn(1, 4),
        retryIntervalMs = retryIntervalMs.coerceIn(300, 2000),
    )
}

object GrabConfigParser {
    private val SPLIT_RE = Regex("[,，、\\s\\r\\n]+")
    private val NAME_SPLIT_RE = Regex("[,，、\\r\\n]+")

    fun parseIndices(raw: String): List<Int> {
        val trimmed = raw.trim()
        if (trimmed.isEmpty()) return emptyList()
        val out = ArrayList<Int>()
        val seen = HashSet<Int>()
        for (part in trimmed.split(SPLIT_RE)) {
            if (part.isEmpty()) continue
            val value = part.toIntOrNull() ?: continue
            if (value >= 1 && seen.add(value)) {
                out.add(value)
            }
        }
        return out
    }

    fun parseNames(raw: String): List<String> {
        return raw.split(NAME_SPLIT_RE)
            .map { it.trim() }
            .filter { it.isNotEmpty() }
            .distinct()
    }

    fun parseSaleTimeMillis(text: String): Long? {
        val clean = text.trim()
        if (clean.isEmpty()) return null
        return try {
            val fmt = SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.CHINA).apply {
                timeZone = TimeZone.getTimeZone("Asia/Shanghai")
                isLenient = false
            }
            fmt.parse(clean)?.time
        } catch (_: Exception) {
            null
        }
    }

    fun validate(cfg: GrabConfig): String? {
        if (cfg.sessionIndices.isEmpty()) return "请至少填写 1 个场次序号（如 1）"
        if (cfg.priceIndices.isEmpty()) return "请至少填写 1 个票档序号（如 1）"
        if (cfg.viewers.isEmpty()) return "请填写观演人姓名（与大麦实名一致）"
        if (cfg.viewers.size != cfg.quantity) {
            return "观演人人数（${cfg.viewers.size}）与购票张数（${cfg.quantity}）不一致"
        }
        if (cfg.saleTimeText.isNotBlank() && parseSaleTimeMillis(cfg.saleTimeText) == null) {
            return "开票时间格式应为 yyyy-MM-dd HH:mm:ss"
        }
        return null
    }
}
