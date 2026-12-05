package com.ticketbot.assistant.ui

import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.provider.Settings
import android.widget.Button
import android.widget.EditText
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import androidx.lifecycle.lifecycleScope
import com.google.android.material.switchmaterial.SwitchMaterial
import com.ticketbot.assistant.R
import com.ticketbot.assistant.config.ConfigStore
import com.ticketbot.assistant.config.DamaiSelectors
import com.ticketbot.assistant.config.GrabConfig
import com.ticketbot.assistant.config.GrabConfigParser
import com.ticketbot.assistant.engine.ServiceBridge
import com.ticketbot.assistant.service.TicketAccessibilityService
import com.ticketbot.assistant.time.NtpClock
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.TimeZone

class MainActivity : AppCompatActivity() {
    private lateinit var store: ConfigStore
    private val ntpClock = NtpClock()

    private lateinit var tvAccStatus: TextView
    private lateinit var tvOverlayStatus: TextView
    private lateinit var etSaleTime: EditText
    private lateinit var etEarlyMs: EditText
    private lateinit var etSessionIdx: EditText
    private lateinit var etPriceIdx: EditText
    private lateinit var etViewers: EditText
    private lateinit var etQuantity: EditText
    private lateinit var swFallback: SwitchMaterial
    private lateinit var tvLogs: TextView

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)
        store = ConfigStore(this)

        tvAccStatus = findViewById(R.id.tv_acc_status)
        tvOverlayStatus = findViewById(R.id.tv_overlay_status)
        etSaleTime = findViewById(R.id.et_sale_time)
        etEarlyMs = findViewById(R.id.et_early_ms)
        etSessionIdx = findViewById(R.id.et_session_idx)
        etPriceIdx = findViewById(R.id.et_price_idx)
        etViewers = findViewById(R.id.et_viewers)
        etQuantity = findViewById(R.id.et_quantity)
        swFallback = findViewById(R.id.sw_fallback)
        tvLogs = findViewById(R.id.tv_logs)

        loadToForm()

        findViewById<Button>(R.id.btn_grant_acc).setOnClickListener {
            startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))
        }
        findViewById<Button>(R.id.btn_grant_overlay).setOnClickListener {
            val intent = Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:$packageName"))
            startActivity(intent)
        }
        findViewById<Button>(R.id.btn_time_now).setOnClickListener {
            etSaleTime.setText("")
        }
        findViewById<Button>(R.id.btn_time_1min).setOnClickListener {
            val fmt = SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.CHINA).apply {
                timeZone = TimeZone.getTimeZone("Asia/Shanghai")
            }
            etSaleTime.setText(fmt.format(Date(System.currentTimeMillis() + 60_000L)))
        }
        findViewById<Button>(R.id.btn_ntp).setOnClickListener {
            lifecycleScope.launch {
                val res = withContext(Dispatchers.IO) { ntpClock.sync() }
                if (res != null) {
                    ServiceBridge.appendLog("NTP(${res.server}): RTT=${res.rttMs}ms, 偏差=${res.offsetMs}ms")
                } else {
                    ServiceBridge.appendLog("NTP 校时失败，请检查网络")
                }
            }
        }
        findViewById<Button>(R.id.btn_save_overlay).setOnClickListener {
            val cfg = saveFromForm() ?: return@setOnClickListener
            val svc = TicketAccessibilityService.instance
            if (svc == null) {
                Toast.makeText(this, "请先开启「无障碍服务」", Toast.LENGTH_SHORT).show()
                return@setOnClickListener
            }
            if (!Settings.canDrawOverlays(this)) {
                Toast.makeText(this, "请先开启「悬浮窗权限」", Toast.LENGTH_SHORT).show()
                return@setOnClickListener
            }
            svc.showOverlay()
            Toast.makeText(this, "已保存(${cfg.sessionIndices}/${cfg.priceIndices})并开启悬浮窗", Toast.LENGTH_SHORT).show()
        }
        findViewById<Button>(R.id.btn_open_damai).setOnClickListener {
            saveFromForm() ?: return@setOnClickListener
            TicketAccessibilityService.instance?.showOverlay()
            val launch = packageManager.getLaunchIntentForPackage(DamaiSelectors.PACKAGE_DAMAI)
            if (launch != null) {
                startActivity(launch)
            } else {
                Toast.makeText(this, "未检测到已安装大麦 App", Toast.LENGTH_SHORT).show()
            }
        }

        lifecycleScope.launch {
            ServiceBridge.snapshot.collect { snap ->
                tvLogs.text = if (snap.logs.isEmpty()) "等待操作…" else snap.logs.joinToString("\n")
                refreshPermissions()
            }
        }
    }

    override fun onResume() {
        super.onResume()
        refreshPermissions()
    }

    private fun refreshPermissions() {
        val accOn = TicketAccessibilityService.instance != null
        tvAccStatus.text = when {
            accOn -> "无障碍服务：已开启"
            isAccessibilityEnabledInSettings() -> "无障碍服务：已被占用（请关闭 PC 版 uiautomator2 或重开开关）"
            else -> "无障碍服务：未开启"
        }
        val ovOn = Settings.canDrawOverlays(this)
        tvOverlayStatus.text = if (ovOn) "悬浮窗权限：已开启" else "悬浮窗权限：未开启"
    }

    private fun isAccessibilityEnabledInSettings(): Boolean {
        val enabled = Settings.Secure.getString(contentResolver, Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES) ?: ""
        return enabled.contains(TicketAccessibilityService::class.java.name)
    }

    private fun loadToForm() {
        val cfg = store.load()
        etSaleTime.setText(cfg.saleTimeText)
        etEarlyMs.setText(cfg.earlyMs.toString())
        etSessionIdx.setText(cfg.sessionIndices.joinToString(", "))
        etPriceIdx.setText(cfg.priceIndices.joinToString(", "))
        etViewers.setText(cfg.viewers.joinToString(", "))
        etQuantity.setText(cfg.quantity.toString())
        swFallback.isChecked = cfg.fallback
    }

    private fun saveFromForm(): GrabConfig? {
        val cfg = GrabConfig(
            saleTimeText = etSaleTime.text.toString().trim(),
            earlyMs = etEarlyMs.text.toString().trim().toIntOrNull() ?: 200,
            sessionIndices = GrabConfigParser.parseIndices(etSessionIdx.text.toString()),
            priceIndices = GrabConfigParser.parseIndices(etPriceIdx.text.toString()),
            viewers = GrabConfigParser.parseNames(etViewers.text.toString()),
            quantity = etQuantity.text.toString().trim().toIntOrNull() ?: 1,
            fallback = swFallback.isChecked,
        ).clamped()
        val err = GrabConfigParser.validate(cfg)
        if (err != null) {
            Toast.makeText(this, err, Toast.LENGTH_SHORT).show()
            return null
        }
        store.save(cfg)
        return cfg
    }
}
