package com.ticketbot.assistant.config

import android.content.Context

class ConfigStore(context: Context) {
    private val prefs = context.getSharedPreferences("ticketbot_cfg", Context.MODE_PRIVATE)

    fun load(): GrabConfig {
        val raw = GrabConfig(
            showName = prefs.getString("show_name", "大麦抢票") ?: "大麦抢票",
            saleTimeText = prefs.getString("sale_time", "") ?: "",
            earlyMs = prefs.getInt("early_ms", 200),
            sessionIndices = GrabConfigParser.parseIndices(prefs.getString("session_indices", "1") ?: "1"),
            priceIndices = GrabConfigParser.parseIndices(prefs.getString("price_indices", "1") ?: "1"),
            viewers = GrabConfigParser.parseNames(prefs.getString("viewers", "") ?: ""),
            quantity = prefs.getInt("quantity", 1),
            fallback = prefs.getBoolean("fallback", true),
            retryIntervalMs = prefs.getInt("retry_interval_ms", 400),
        )
        return raw.clamped()
    }

    fun save(cfg: GrabConfig) {
        val c = cfg.clamped()
        prefs.edit()
            .putString("show_name", c.showName)
            .putString("sale_time", c.saleTimeText)
            .putInt("early_ms", c.earlyMs)
            .putString("session_indices", c.sessionIndices.joinToString(", "))
            .putString("price_indices", c.priceIndices.joinToString(", "))
            .putString("viewers", c.viewers.joinToString(", "))
            .putInt("quantity", c.quantity)
            .putBoolean("fallback", c.fallback)
            .putInt("retry_interval_ms", c.retryIntervalMs)
            .apply()
    }
}
