package app.tvcloud.mobile

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.outlined.Movie
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import coil3.compose.AsyncImage

internal val Ink = Color(0xFF0B0B0D)
internal val SurfaceInk = Color(0xFF1C1C1E)
internal val CardInk = Color(0xFF2C2C2E)
internal val MainText = Color(0xFFF5F5F7)
internal val Muted = Color(0xFFD1D1D6)
internal val Subtle = Color(0xFFAEAEB2)
internal val ActionColor = Color.White
internal val SelectedFill = Color(0x24FFFFFF)
internal val SelectedBorder = Color(0x70FFFFFF)
internal val Border = Color(0xFF37373B)
internal val BorderStrong = Color(0xFF58585E)

internal val AliColor = Color(0xFF6695FF)
internal val AliBg = Color(0x246695FF)
internal val QuarkColor = Color(0xFFA093FF)
internal val QuarkBg = Color(0x24A093FF)
internal val OkColor = Color(0xFF75E2A0)
internal val OkBg = Color(0x2475E2A0)
internal val WarnColor = Color(0xFFFFD080)
internal val WarnBg = Color(0x24FFD080)

internal val PanelShape = RoundedCornerShape(14.dp)

@Composable
internal fun BrandEmblem(modifier: Modifier = Modifier) {
    Box(
        modifier
            .size(28.dp)
            .background(Brush.linearGradient(listOf(Color(0xFF48484D), Color(0xFF1C1C1E))), RoundedCornerShape(8.dp))
            .border(1.dp, SelectedBorder, RoundedCornerShape(8.dp)),
        contentAlignment = Alignment.Center
    ) {
        Box(
            Modifier
                .size(width = 18.dp, height = 13.dp)
                .border(1.5.dp, ActionColor, RoundedCornerShape(3.dp)),
            contentAlignment = Alignment.Center
        ) {
            Icon(Icons.Filled.PlayArrow, contentDescription = null, tint = MainText, modifier = Modifier.size(10.dp))
        }
    }
}

@Composable
internal fun SpecPill(
    text: String,
    containerColor: Color = Color(0x14FFFFFF),
    contentColor: Color = Muted,
    borderColor: Color = Border,
    modifier: Modifier = Modifier
) {
    Surface(
        modifier = modifier,
        shape = RoundedCornerShape(6.dp),
        color = containerColor,
        border = BorderStroke(1.dp, borderColor)
    ) {
        Text(
            text = text,
            modifier = Modifier.padding(horizontal = 7.dp, vertical = 2.dp),
            color = contentColor,
            style = MaterialTheme.typography.labelSmall,
            fontWeight = FontWeight.SemiBold,
            maxLines = 1
        )
    }
}

@Composable
internal fun Artwork(url: String?, label: String?, modifier: Modifier = Modifier, scale: ContentScale = ContentScale.Crop) {
    Box(modifier.background(SurfaceInk), contentAlignment = Alignment.Center) {
        Icon(Icons.Outlined.Movie, contentDescription = null, tint = Muted, modifier = Modifier.size(28.dp))
        if (!url.isNullOrBlank()) AsyncImage(model = url, contentDescription = label, contentScale = scale, modifier = Modifier.fillMaxSize())
    }
}

@Composable
internal fun EditorialTitle(title: String, modifier: Modifier = Modifier) {
    Text(
        title,
        modifier,
        color = MainText,
        style = MaterialTheme.typography.headlineLarge.copy(fontSize = 26.sp, lineHeight = 34.sp, letterSpacing = (-0.5).sp),
        maxLines = 2, overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis,
        fontWeight = FontWeight.ExtraBold
    )
}

@Composable
internal fun PhoneHeader(title: String, back: (() -> Unit)? = null) {
    Row(
        Modifier.fillMaxWidth().statusBarsPadding().padding(horizontal = 8.dp),
        verticalAlignment = Alignment.CenterVertically
    ) {
        if (back != null) IconButton(onClick = back) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "返回", tint = MainText) }
        Text(
            title,
            Modifier.padding(start = if (back == null) 12.dp else 4.dp, top = 12.dp, bottom = 12.dp),
            color = MainText,
            style = MaterialTheme.typography.titleLarge,
            fontWeight = FontWeight.Bold
        )
    }
}

@Composable
internal fun PageState(message: String, modifier: Modifier = Modifier, loading: Boolean = false, retry: (() -> Unit)? = null) {
    Column(
        modifier.fillMaxWidth().padding(24.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(14.dp)
    ) {
        if (loading) CircularProgressIndicator(Modifier.size(26.dp), color = ActionColor, strokeWidth = 2.dp)
        Text(message, color = Muted, textAlign = TextAlign.Center, style = MaterialTheme.typography.bodyMedium)
        if (retry != null) Button(onClick = retry, shape = RoundedCornerShape(10.dp),
            colors = ButtonDefaults.buttonColors(containerColor = ActionColor, contentColor = Ink)) {
            Text("重试", fontWeight = FontWeight.Bold)
        }
    }
}
