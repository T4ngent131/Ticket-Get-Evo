package com.ticketbot.assistant.engine

enum class GrabState(val label: String) {
    IDLE("待命"),
    WAITING("倒计时"),
    BUYING("抢购"),
    SELECT_SESSION("选场次"),
    SELECT_PRICE("选票档"),
    CONFIRM("确认"),
    SELECT_VIEWER("选观演人"),
    SUBMIT("提交"),
    SUCCESS("已到付款页"),
    TAKEOVER("人工接管"),
    SOLD_OUT("售罄/无票"),
    RISK_STOP("风控停机"),
    STOPPED("已停止");

    val isTerminal: Boolean
        get() = this == SUCCESS || this == TAKEOVER || this == SOLD_OUT || this == RISK_STOP || this == STOPPED || this == IDLE
}

data class GrabUiSnapshot(
    val state: GrabState = GrabState.IDLE,
    val running: Boolean = false,
    val elapsedMs: Long = 0L,
    val hint: String = "",
    val riskCount: Int = 0,
    val serviceConnected: Boolean = false,
    val logs: List<String> = emptyList(),
)
