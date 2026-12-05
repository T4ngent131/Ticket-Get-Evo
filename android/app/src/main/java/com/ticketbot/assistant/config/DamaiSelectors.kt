package com.ticketbot.assistant.config

object DamaiSelectors {
    const val PACKAGE_DAMAI = "cn.damai"
    val PAYMENT_PACKAGES = setOf("com.eg.android.AlipayGphone", "com.tencent.mm")

    const val BUY_BUTTON_ID = "cn.damai:id/trade_project_detail_purchase_status_bar_container_fl"
    val BUY_TEXTS = listOf("立即购票", "特惠购票", "立即预订", "立即购买", "选座购票")

    const val OPTION_ITEM_ID = "cn.damai:id/ll_perform_item"
    const val CONFIRM_BUTTON_ID = "cn.damai:id/btn_buy_view"
    val CONFIRM_TEXTS = listOf("确定", "提交", "确认")

    val QUANTITY_PLUS_TEXTS = listOf("+", "＋", "增加")
    const val VIEWER_CHECKBOX_ID = "cn.damai:id/checkbox"
    val VIEWER_SECTION_MARKERS = listOf("选择观演人", "观演人", "实名观演人", "添加观演人")
    val SUBMIT_TEXTS = listOf("立即提交", "提交订单", "确认订单")

    val PAYMENT_MARKERS = listOf(
        "立即支付", "确认付款", "立即付款", "去支付", "确认支付", "确认交易",
        "支付剩余时间", "实付款", "支付宝付款"
    )
    val SLIDER_MARKERS = listOf("滑块", "请拖动", "安全验证", "验证码")
    val SEAT_MARKERS = listOf("选座", "请选择座位")
    val RISK_MARKERS = listOf("F-10012", "下单人数过多", "访问被拒绝", "请稍后再试")
    val SOLD_OUT_MARKERS = listOf("售罄", "缺货登记", "暂时无票")
    val NOT_STARTED_MARKERS = listOf("开售提醒", "未开售", "即将开售")
}
