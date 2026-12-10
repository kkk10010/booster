package com.v2ray.ang.ui.mobile.main.component

import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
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
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.scale
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.v2ray.ang.ui.mobile.main.MainAction
import com.v2ray.ang.vm.MainViewModel

private val BrandOrange = Color(0xFFFF7A18)
private val BrandDeep = Color(0xFFC63A00)
private val BgTop = Color(0xFF171310)
private val BgMid = Color(0xFF0F0C0A)
private val TextPrimary = Color(0xFFF7F3EF)
private val TextMuted = Color(0xFF9C948D)
private val CardBg = Color(0xFF221C18)

@Composable
fun BoosterHome(
    mainViewModel: MainViewModel,
    onAction: (MainAction) -> Unit,
    onNavigate: (MainDestination) -> Unit,
) {
    val uiState by mainViewModel.uiState.collectAsStateWithLifecycle()
    val groups = uiState.groups
    var showNodes by rememberSaveable { mutableStateOf(false) }

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(Brush.verticalGradient(listOf(BgTop, BgMid)))
    ) {
        if (groups.isEmpty()) {
            EmptyHome(onAction = onAction, onNavigate = onNavigate)
            return@Box
        }

        val groupId = uiState.selectedGroupId.ifBlank { groups.first().id }
        val groupFlow = remember(groupId) { mainViewModel.serverGroupState(groupId) }
        val groupState by groupFlow.collectAsStateWithLifecycle()
        val rows = groupState.rows
        val current = rows.firstOrNull { it.guid == uiState.selectedGuid }
        val statusText = mainViewModel.formatStatus(uiState.status)
        val isRunning = uiState.isRunning

        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(horizontal = 24.dp),
            horizontalAlignment = Alignment.CenterHorizontally
        ) {
            Spacer(Modifier.height(28.dp))
            Text(
                text = "極速加速器",
                color = TextPrimary,
                fontSize = 20.sp,
                fontWeight = FontWeight.SemiBold
            )
            Spacer(Modifier.height(4.dp))
            Text(
                text = if (isRunning) "已連線 · 流量已加密轉發" else "未連線",
                color = if (isRunning) BrandOrange else TextMuted,
                fontSize = 13.sp
            )

            Spacer(Modifier.weight(1f))

            ConnectOrb(
                isRunning = isRunning,
                statusText = statusText,
                onClick = { onAction(MainAction.ToggleService) }
            )

            Spacer(Modifier.height(22.dp))

            CurrentNodeCard(
                title = current?.remarks ?: "尚未選擇節點",
                subtitle = current?.typeDescription ?: "點這裡切換線路",
                delayMillis = current?.testDelayMillis ?: -1L,
                onClick = { showNodes = true }
            )

            Spacer(Modifier.weight(0.8f))

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(12.dp)
            ) {
                ActionTile("測速", Modifier.weight(1f)) {
                    onAction(MainAction.TestCurrentServer)
                }
                ActionTile("節點", Modifier.weight(1f)) { showNodes = true }
                ActionTile("設定", Modifier.weight(1f)) {
                    onNavigate(MainDestination.Settings)
                }
            }
            Spacer(Modifier.height(28.dp))
        }

        if (showNodes) {
            NodeSheet(
                rows = rows,
                selectedGuid = uiState.selectedGuid,
                onDismiss = { showNodes = false },
                onSelect = { guid ->
                    onAction(MainAction.SelectServer(guid))
                    showNodes = false
                },
                onImport = {
                    showNodes = false
                    onAction(MainAction.ImportClipboard)
                }
            )
        }
    }
}

@Composable
private fun ConnectOrb(
    isRunning: Boolean,
    statusText: String,
    onClick: () -> Unit,
) {
    val transition = rememberInfiniteTransition(label = "orb")
    val breathe by transition.animateFloat(
        initialValue = 1f,
        targetValue = 1.06f,
        animationSpec = infiniteRepeatable(
            animation = tween(1600, easing = LinearEasing),
            repeatMode = RepeatMode.Reverse
        ),
        label = "breathe"
    )
    val spin by transition.animateFloat(
        initialValue = 0f,
        targetValue = 360f,
        animationSpec = infiniteRepeatable(
            animation = tween(3600, easing = LinearEasing),
            repeatMode = RepeatMode.Restart
        ),
        label = "spin"
    )

    Box(
        modifier = Modifier.size(260.dp),
        contentAlignment = Alignment.Center
    ) {
        Canvas(Modifier.fillMaxSize()) {
            val ringWidth = 6.dp.toPx()
            drawArc(
                brush = Brush.sweepGradient(
                    listOf(
                        Color.Transparent,
                        BrandOrange.copy(alpha = 0.9f),
                        BrandDeep.copy(alpha = 0.2f),
                        Color.Transparent
                    )
                ),
                startAngle = spin,
                sweepAngle = 200f,
                useCenter = false,
                topLeft = Offset(ringWidth, ringWidth),
                size = Size(size.width - ringWidth * 2, size.height - ringWidth * 2),
                style = Stroke(width = ringWidth, cap = StrokeCap.Round)
            )
        }

        Box(
            modifier = Modifier
                .size(210.dp)
                .scale(if (isRunning) breathe else 1f)
                .clip(CircleShape)
                .background(
                    if (isRunning) {
                        Brush.radialGradient(listOf(BrandOrange, BrandDeep))
                    } else {
                        Brush.radialGradient(listOf(CardBg, Color(0xFF151110)))
                    }
                )
                .clickable(onClick = onClick),
            contentAlignment = Alignment.Center
        ) {
            Column(horizontalAlignment = Alignment.CenterHorizontally) {
                Text(
                    text = if (isRunning) "斷開" else "連接",
                    color = if (isRunning) Color.White else TextPrimary,
                    fontSize = 30.sp,
                    fontWeight = FontWeight.Bold
                )
                Spacer(Modifier.height(6.dp))
                Text(
                    text = "一鍵加速",
                    color = if (isRunning) Color.White.copy(alpha = 0.75f) else TextMuted,
                    fontSize = 12.sp
                )
            }
        }
    }

    Spacer(Modifier.height(14.dp))
    Text(
        text = statusText,
        color = TextMuted,
        fontSize = 12.sp,
        textAlign = TextAlign.Center,
        maxLines = 2,
        overflow = TextOverflow.Ellipsis
    )
}

@Composable
private fun CurrentNodeCard(
    title: String,
    subtitle: String,
    delayMillis: Long,
    onClick: () -> Unit,
) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(18.dp))
            .background(CardBg)
            .clickable(onClick = onClick)
            .padding(horizontal = 18.dp, vertical = 16.dp),
        verticalAlignment = Alignment.CenterVertically
    ) {
        Box(
            modifier = Modifier
                .size(9.dp)
                .clip(CircleShape)
                .background(if (delayMillis >= 0) Color(0xFF3DDC84) else TextMuted)
        )
        Spacer(Modifier.width(12.dp))
        Column(Modifier.weight(1f)) {
            Text(
                text = title,
                color = TextPrimary,
                fontSize = 15.sp,
                fontWeight = FontWeight.Medium,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis
            )
            Spacer(Modifier.height(3.dp))
            Text(
                text = subtitle,
                color = TextMuted,
                fontSize = 12.sp,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis
            )
        }
        if (delayMillis >= 0) {
            Text(
                text = "${delayMillis}ms",
                color = BrandOrange,
                fontSize = 13.sp,
                fontWeight = FontWeight.SemiBold
            )
        }
    }
}

@Composable
private fun ActionTile(label: String, modifier: Modifier = Modifier, onClick: () -> Unit) {
    Box(
        modifier = modifier
            .clip(RoundedCornerShape(14.dp))
            .background(CardBg)
            .clickable(onClick = onClick)
            .padding(vertical = 14.dp),
        contentAlignment = Alignment.Center
    ) {
        Text(text = label, color = TextPrimary, fontSize = 13.sp)
    }
}

@Composable
private fun NodeSheet(
    rows: List<ServerRowUiModel>,
    selectedGuid: String?,
    onDismiss: () -> Unit,
    onSelect: (String) -> Unit,
    onImport: () -> Unit,
) {
    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(BgMid.copy(alpha = 0.97f))
    ) {
        Column(Modifier.fillMaxSize()) {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 20.dp, vertical = 18.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(
                    text = "選擇節點",
                    color = TextPrimary,
                    fontSize = 17.sp,
                    fontWeight = FontWeight.SemiBold,
                    modifier = Modifier.weight(1f)
                )
                Text(
                    text = "關閉",
                    color = TextMuted,
                    fontSize = 14.sp,
                    modifier = Modifier.clickable(onClick = onDismiss)
                )
            }

            if (rows.isEmpty()) {
                Column(
                    modifier = Modifier.fillMaxSize(),
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.Center
                ) {
                    Text(text = "還沒有節點", color = TextMuted, fontSize = 14.sp)
                    Spacer(Modifier.height(14.dp))
                    Box(
                        modifier = Modifier
                            .clip(RoundedCornerShape(12.dp))
                            .background(BrandOrange)
                            .clickable(onClick = onImport)
                            .padding(horizontal = 22.dp, vertical = 12.dp)
                    ) {
                        Text("從剪貼簿匯入", color = Color.White, fontSize = 14.sp)
                    }
                }
            } else {
                LazyColumn(Modifier.fillMaxSize()) {
                    items(rows, key = { it.guid }) { row ->
                        val isSelected = row.guid == selectedGuid
                        Row(
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(horizontal = 16.dp, vertical = 4.dp)
                                .clip(RoundedCornerShape(14.dp))
                                .background(if (isSelected) BrandOrange.copy(alpha = 0.16f) else CardBg)
                                .clickable { onSelect(row.guid) }
                                .padding(horizontal = 16.dp, vertical = 14.dp),
                            verticalAlignment = Alignment.CenterVertically
                        ) {
                            Column(Modifier.weight(1f)) {
                                Text(
                                    text = row.remarks,
                                    color = if (isSelected) BrandOrange else TextPrimary,
                                    fontSize = 14.sp,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis
                                )
                                Spacer(Modifier.height(3.dp))
                                Text(
                                    text = row.typeDescription,
                                    color = TextMuted,
                                    fontSize = 11.sp,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis
                                )
                            }
                            if (row.testDelayMillis >= 0) {
                                Text(
                                    text = "${row.testDelayMillis}ms",
                                    color = if (row.testDelayMillis < 300) Color(0xFF3DDC84) else BrandOrange,
                                    fontSize = 12.sp
                                )
                            }
                        }
                    }
                    item {
                        Spacer(Modifier.height(14.dp))
                        Box(
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(horizontal = 16.dp)
                                .clip(RoundedCornerShape(14.dp))
                                .background(CardBg)
                                .clickable(onClick = onImport)
                                .padding(vertical = 14.dp),
                            contentAlignment = Alignment.Center
                        ) {
                            Text("從剪貼簿匯入節點", color = TextMuted, fontSize = 13.sp)
                        }
                        Spacer(Modifier.height(28.dp))
                    }
                }
            }
        }
    }
}

@Composable
private fun EmptyHome(
    onAction: (MainAction) -> Unit,
    onNavigate: (MainDestination) -> Unit,
) {
    Column(
        modifier = Modifier
            .fillMaxSize()
            .padding(24.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.Center
    ) {
        Text(
            text = "還沒有節點",
            color = TextPrimary,
            fontSize = 18.sp,
            fontWeight = FontWeight.SemiBold
        )
        Spacer(Modifier.height(8.dp))
        Text(text = "先匯入一條線路再開始加速", color = TextMuted, fontSize = 13.sp)
        Spacer(Modifier.height(22.dp))
        Box(
            modifier = Modifier
                .clip(RoundedCornerShape(14.dp))
                .background(BrandOrange)
                .clickable { onAction(MainAction.ImportClipboard) }
                .padding(horizontal = 26.dp, vertical = 14.dp)
        ) {
            Text("從剪貼簿匯入", color = Color.White, fontSize = 15.sp)
        }
        Spacer(Modifier.height(14.dp))
        Box(
            modifier = Modifier
                .clip(RoundedCornerShape(14.dp))
                .background(CardBg)
                .clickable { onNavigate(MainDestination.Settings) }
                .padding(horizontal = 26.dp, vertical = 14.dp)
        ) {
            Text("設定", color = TextMuted, fontSize = 14.sp)
        }
    }
}
