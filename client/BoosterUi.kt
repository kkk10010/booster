package com.v2ray.ang.booster

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.v2ray.ang.core.LauncherManager
import com.v2ray.ang.ui.mobile.main.MainAction
import com.v2ray.ang.ui.mobile.main.component.BoosterHome
import com.v2ray.ang.ui.mobile.main.component.MainDestination
import com.v2ray.ang.vm.MainViewModel
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

private val UiBrand = Color(0xFFFF7A18)
private val UiDeep = Color(0xFFC63A00)
private val UiBgTop = Color(0xFF171310)
private val UiBgMid = Color(0xFF0F0C0A)
private val UiText = Color(0xFFF7F3EF)
private val UiMuted = Color(0xFF9C948D)
private val UiCard = Color(0xFF221C18)

private fun dateText(epochSec: Long): String {
    if (epochSec <= 0L) return "未开通"
    val fmt = SimpleDateFormat("yyyy-MM-dd", Locale.getDefault())
    return fmt.format(Date(epochSec * 1000))
}

@Composable
fun BoosterRoot(
    mainViewModel: MainViewModel,
    onAction: (MainAction) -> Unit,
    onNavigate: (MainDestination) -> Unit,
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var token by remember { mutableStateOf(BoosterStore.token(context)) }
    var user by remember { mutableStateOf(BoosterStore.cachedUser(context)) }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    var plans by remember { mutableStateOf<List<BoosterPlan>>(emptyList()) }
    var order by remember { mutableStateOf<BoosterOrder?>(null) }

    LaunchedEffect(token) {
        val t = token ?: return@LaunchedEffect
        busy = true
        error = null
        runCatching { withContext(Dispatchers.IO) { BoosterApi.me(t) } }
            .onSuccess {
                user = it
                BoosterStore.saveUser(context, it)
            }
            .onFailure {
                val e = it
                if (e is BoosterApiException && e.status == 401) {
                    BoosterStore.logout(context)
                    token = null
                    user = null
                } else {
                    error = e.message ?: "无法连接服务器"
                }
            }
        busy = false
    }

    LaunchedEffect(token, user?.active, user?.expireAt) {
        val t = token ?: return@LaunchedEffect
        if (user?.active != true) return@LaunchedEffect
        val signature = "$t:${user?.expireAt}"
        if (BoosterStore.importedSignature(context) == signature) return@LaunchedEffect
        val links = runCatching {
            withContext(Dispatchers.IO) { BoosterApi.subscription(t) }
        }.getOrNull() ?: return@LaunchedEffect
        if (links.isNotEmpty()) {
            onAction(MainAction.ImportBatchConfig(links.joinToString("\n")))
            BoosterStore.markImported(context, signature)
        }
    }

    // 会员到期：立即断开连接并清空已下发节点，直到重新充值
    var wasActive by remember { mutableStateOf(BoosterStore.cachedUser(context)?.active == true) }
    LaunchedEffect(user?.active, token) {
        val active = user?.active == true
        if (wasActive && !active && token != null) {
            runCatching { LauncherManager.stopService(context) }
            onAction(MainAction.RemoveAllServers)
            // 清掉导入标记：恢复会员后会重新拉一次节点
            BoosterStore.markImported(context, "")
        }
        wasActive = active
    }

    // 每 30 秒复核会员状态，到期立即生效
    LaunchedEffect(token) {
        val t = token ?: return@LaunchedEffect
        while (true) {
            delay(30_000)
            runCatching { withContext(Dispatchers.IO) { BoosterApi.me(t) } }
                .onSuccess {
                    user = it
                    BoosterStore.saveUser(context, it)
                }
        }
    }

    LaunchedEffect(token) {
        if (token == null) return@LaunchedEffect
        if (plans.isEmpty()) {
            plans = runCatching {
                withContext(Dispatchers.IO) { BoosterApi.plans() }
            }.getOrDefault(emptyList())
        }
    }

    when {
        token == null -> AuthScreen(
            busy = busy,
            error = error,
            onSubmit = { username, password, register ->
                busy = true
                error = null
                scope.launch {
                    runCatching {
                        withContext(Dispatchers.IO) {
                            if (register) BoosterApi.register(username, password)
                            else BoosterApi.login(username, password)
                        }
                    }.onSuccess { (newToken, newUser) ->
                        BoosterStore.saveSession(context, newToken, newUser)
                        token = newToken
                        user = newUser
                    }.onFailure {
                        error = it.message ?: "请求失败"
                    }
                    busy = false
                }
            }
        )

        user?.active != true -> PaywallScreen(
            user = user,
            plans = plans,
            busy = busy,
            error = error,
            order = order,
            onCloseOrder = { order = null },
            onBuy = { planId ->
                val t = token
                if (t != null) {
                    busy = true
                    error = null
                    scope.launch {
                        runCatching { withContext(Dispatchers.IO) { BoosterApi.createOrder(t, planId) } }
                            .onSuccess { order = it }
                            .onFailure { error = it.message ?: "下单失败" }
                        busy = false
                    }
                }
            },
            onPoll = {
                val t = token
                val o = order
                if (t != null && o != null) {
                    scope.launch {
                        val st = runCatching {
                            withContext(Dispatchers.IO) { BoosterApi.queryOrder(t, o.id) }
                        }.getOrDefault("pending")
                        if (st == "paid") {
                            runCatching { withContext(Dispatchers.IO) { BoosterApi.me(t) } }
                                .onSuccess { user = it; BoosterStore.saveUser(context, it); order = null }
                        }
                    }
                }
            },
            onCheckPaid = {
                val t = token
                val o = order
                if (t != null && o != null) {
                    scope.launch {
                        val st = runCatching {
                            withContext(Dispatchers.IO) { BoosterApi.queryOrder(t, o.id) }
                        }.getOrDefault("pending")
                        if (st == "paid") {
                            runCatching { withContext(Dispatchers.IO) { BoosterApi.me(t) } }
                                .onSuccess { user = it; BoosterStore.saveUser(context, it); order = null }
                        } else {
                            error = "暫未查到轉帳，請確認金額與地址後再試"
                        }
                    }
                }
            },
            onRedeem = { code ->
                val t = token
                if (t != null) {
                    busy = true
                    error = null
                    scope.launch {
                        runCatching {
                            withContext(Dispatchers.IO) { BoosterApi.redeem(t, code) }
                        }.onSuccess {
                            user = it
                            BoosterStore.saveUser(context, it)
                        }.onFailure {
                            error = it.message ?: "兑换失败"
                        }
                        busy = false
                    }
                }
            },
            onRefresh = {
                val t = token
                if (t != null) {
                    busy = true
                    scope.launch {
                        runCatching { withContext(Dispatchers.IO) { BoosterApi.me(t) } }
                            .onSuccess {
                                user = it
                                BoosterStore.saveUser(context, it)
                                error = null
                            }
                            .onFailure { error = it.message ?: "刷新失败" }
                        busy = false
                    }
                }
            },
            onLogout = {
                BoosterStore.logout(context)
                token = null
                user = null
            }
        )

        else -> BoosterHome(mainViewModel, onAction, onNavigate)
    }
}

@Composable
private fun AuthScreen(
    busy: Boolean,
    error: String?,
    onSubmit: (String, String, Boolean) -> Unit,
) {
    var register by remember { mutableStateOf(false) }
    var username by remember { mutableStateOf("") }
    var password by remember { mutableStateOf("") }

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(Brush.verticalGradient(listOf(UiBgTop, UiBgMid)))
    ) {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 28.dp),
            horizontalAlignment = Alignment.CenterHorizontally
        ) {
            Spacer(Modifier.height(96.dp))
            Box(
                modifier = Modifier
                    .width(72.dp)
                    .height(72.dp)
                    .clip(CircleShape)
                    .background(Brush.radialGradient(listOf(UiBrand, UiDeep)))
            )
            Spacer(Modifier.height(22.dp))
            Text(
                text = "極速加速器",
                color = UiText,
                fontSize = 24.sp,
                fontWeight = FontWeight.Bold
            )
            Spacer(Modifier.height(6.dp))
            Text(
                text = if (register) "註冊後開通會員即可使用" else "登入你的帳號",
                color = UiMuted,
                fontSize = 13.sp
            )
            Spacer(Modifier.height(34.dp))

            OutlinedTextField(
                value = username,
                onValueChange = { username = it },
                label = { Text("用户名") },
                singleLine = true,
                colors = fieldColors(),
                modifier = Modifier.fillMaxWidth()
            )
            Spacer(Modifier.height(12.dp))
            OutlinedTextField(
                value = password,
                onValueChange = { password = it },
                label = { Text("密码") },
                singleLine = true,
                visualTransformation = PasswordVisualTransformation(),
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
                colors = fieldColors(),
                modifier = Modifier.fillMaxWidth()
            )

            if (error != null) {
                Spacer(Modifier.height(10.dp))
                Text(
                    text = error,
                    color = Color(0xFFFF6B6B),
                    fontSize = 12.sp,
                    textAlign = TextAlign.Center,
                    modifier = Modifier.fillMaxWidth()
                )
            }

            Spacer(Modifier.height(22.dp))
            Button(
                onClick = { onSubmit(username.trim(), password, register) },
                enabled = !busy && username.isNotBlank() && password.length >= 6,
                shape = RoundedCornerShape(14.dp),
                colors = ButtonDefaults.buttonColors(containerColor = UiBrand),
                modifier = Modifier
                    .fillMaxWidth()
                    .height(50.dp)
            ) {
                Text(if (busy) "请稍候…" else if (register) "註冊並登入" else "登入")
            }

            Spacer(Modifier.height(14.dp))
            Text(
                text = if (register) "已有帳號？返回登入" else "還沒有帳號？註冊一個",
                color = UiMuted,
                fontSize = 13.sp,
                modifier = Modifier
                    .clickable { register = !register }
                    .padding(8.dp)
            )
        }
    }
}

@Composable
private fun PaywallScreen(
    user: BoosterUser?,
    plans: List<BoosterPlan>,
    busy: Boolean,
    error: String?,
    order: BoosterOrder?,
    onCloseOrder: () -> Unit,
    onBuy: (String) -> Unit,
    onCheckPaid: () -> Unit,
    onPoll: () -> Unit,
    onRedeem: (String) -> Unit,
    onRefresh: () -> Unit,
    onLogout: () -> Unit,
) {
    var code by remember { mutableStateOf("") }
    val context = LocalContext.current

    LaunchedEffect(order?.id) {
        if (order == null) return@LaunchedEffect
        repeat(150) {
            delay(6000)
            onPoll()
        }
    }

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(Brush.verticalGradient(listOf(UiBgTop, UiBgMid)))
    ) {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 24.dp)
        ) {
            Spacer(Modifier.height(58.dp))
            Text(text = "開通會員", color = UiText, fontSize = 22.sp, fontWeight = FontWeight.Bold)
            Spacer(Modifier.height(6.dp))
            Text(
                text = "${user?.username ?: ""} · 到期 ${dateText(user?.expireAt ?: 0L)}",
                color = UiMuted,
                fontSize = 13.sp
            )

            Spacer(Modifier.height(22.dp))
            plans.forEach { plan ->
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(vertical = 5.dp)
                        .clip(RoundedCornerShape(16.dp))
                        .background(UiCard)
                        .clickable { onBuy(plan.id) }
                        .padding(horizontal = 18.dp, vertical = 16.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Column(Modifier.weight(1f)) {
                        Text(plan.name, color = UiText, fontSize = 16.sp, fontWeight = FontWeight.Medium)
                        Spacer(Modifier.height(3.dp))
                        Text("${plan.days} 天 · 一次付款", color = UiMuted, fontSize = 12.sp)
                    }
                    Text("${plan.price} USDT", color = UiBrand, fontSize = 17.sp, fontWeight = FontWeight.Bold)
                }
            }
            if (plans.isEmpty()) {
                Text("方案加载中…（需要服务器可达）", color = UiMuted, fontSize = 12.sp)
            }

            if (order != null) {
                Spacer(Modifier.height(22.dp))
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(16.dp))
                        .background(UiCard)
                        .padding(18.dp)
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(
                            text = "訂單 ${order.id}",
                            color = UiText,
                            fontSize = 14.sp,
                            fontWeight = FontWeight.Medium,
                            modifier = Modifier.weight(1f)
                        )
                        Text(
                            text = "${order.amount} USDT",
                            color = UiBrand,
                            fontSize = 14.sp,
                            fontWeight = FontWeight.Bold
                        )
                    }
                    Spacer(Modifier.height(6.dp))
                    Text(
                        text = "應付 ${order.payAmount} USDT（多轉少轉 0.5 內都算）",
                        color = UiMuted,
                        fontSize = 12.sp
                    )
                    Spacer(Modifier.height(14.dp))
                    order.methods.forEach { m ->
                        Row(
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(vertical = 5.dp)
                                .clip(RoundedCornerShape(12.dp))
                                .background(Color(0xFF1A1512))
                                .padding(horizontal = 12.dp, vertical = 10.dp),
                            verticalAlignment = Alignment.CenterVertically
                        ) {
                            Column(Modifier.weight(1f)) {
                                Text(m.network, color = UiText, fontSize = 13.sp)
                                Spacer(Modifier.height(2.dp))
                                Text(
                                    text = m.address,
                                    color = UiMuted,
                                    fontSize = 11.sp,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis
                                )
                            }
                            Text(
                                text = "複製",
                                color = UiBrand,
                                fontSize = 12.sp,
                                modifier = Modifier
                                    .clickable { copyText(context, m.address) }
                                    .padding(6.dp)
                            )
                        }
                    }
                    Spacer(Modifier.height(12.dp))
                    Text(
                        text = order.hint,
                        color = UiMuted,
                        fontSize = 11.sp
                    )
                    Spacer(Modifier.height(12.dp))
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        Box(
                            modifier = Modifier
                                .weight(1f)
                                .clip(RoundedCornerShape(12.dp))
                                .background(UiBrand)
                                .clickable { onCheckPaid() }
                                .padding(vertical = 12.dp),
                            contentAlignment = Alignment.Center
                        ) {
                            Text(
                                if (busy) "查詢中…" else "我已轉帳",
                                color = Color.White,
                                fontSize = 13.sp
                            )
                        }
                        Box(
                            modifier = Modifier
                                .weight(1f)
                                .clip(RoundedCornerShape(12.dp))
                                .background(Color(0xFF2E2721))
                                .clickable { onCloseOrder() }
                                .padding(vertical = 12.dp),
                            contentAlignment = Alignment.Center
                        ) {
                            Text("關閉", color = UiMuted, fontSize = 13.sp)
                        }
                    }
                }
            }

            Spacer(Modifier.height(26.dp))
            Text(text = "卡密兌換", color = UiText, fontSize = 15.sp, fontWeight = FontWeight.Medium)
            Spacer(Modifier.height(10.dp))
            OutlinedTextField(
                value = code,
                onValueChange = { code = it.uppercase() },
                label = { Text("輸入卡密，例如 BST-XXXX") },
                singleLine = true,
                colors = fieldColors(),
                modifier = Modifier.fillMaxWidth()
            )
            Spacer(Modifier.height(12.dp))
            Button(
                onClick = { onRedeem(code.trim()) },
                enabled = !busy && code.isNotBlank(),
                shape = RoundedCornerShape(14.dp),
                colors = ButtonDefaults.buttonColors(containerColor = UiBrand),
                modifier = Modifier
                    .fillMaxWidth()
                    .height(48.dp)
            ) {
                Text("兌換並開通")
            }

            if (error != null) {
                Spacer(Modifier.height(10.dp))
                Text(error, color = Color(0xFFFF6B6B), fontSize = 12.sp)
            }

            Spacer(Modifier.height(20.dp))
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                Text(
                    text = "刷新狀態",
                    color = UiMuted,
                    fontSize = 13.sp,
                    modifier = Modifier
                        .weight(1f)
                        .clip(RoundedCornerShape(12.dp))
                        .background(UiCard)
                        .clickable { onRefresh() }
                        .padding(vertical = 13.dp),
                    textAlign = TextAlign.Center
                )
                Text(
                    text = "退出登入",
                    color = UiMuted,
                    fontSize = 13.sp,
                    modifier = Modifier
                        .weight(1f)
                        .clip(RoundedCornerShape(12.dp))
                        .background(UiCard)
                        .clickable { onLogout() }
                        .padding(vertical = 13.dp),
                    textAlign = TextAlign.Center
                )
            }
            Spacer(Modifier.height(40.dp))
        }
    }
}

@Composable
private fun fieldColors() = OutlinedTextFieldDefaults.colors(
    focusedTextColor = UiText,
    unfocusedTextColor = UiText,
    focusedLabelColor = UiBrand,
    unfocusedLabelColor = UiMuted,
    focusedBorderColor = UiBrand,
    unfocusedBorderColor = Color(0xFF3A322C),
    cursorColor = UiBrand,
)

private fun copyText(context: Context, text: String) {
    val cm = context.getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager ?: return
    cm.setPrimaryClip(ClipData.newPlainText("booster", text))
}
