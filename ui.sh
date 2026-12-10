#!/usr/bin/env bash
# 把 v2rayNG 的主界面换成「一鍵加速」首页（獵豹风格）
# 用法: bash ui.sh <v2rayNG仓库根目录>
set -euo pipefail

REPO="${1:-upstream}"
SRC_DIR="$(cd "$(dirname "$0")" && pwd)"
APP="$REPO/V2rayNG/app/src/main/java/com/v2ray/ang"
TARGET="$APP/ui/mobile/main/component/BoosterHome.kt"
ACTIVITY="$APP/ui/mobile/main/MainActivity.kt"

[ -f "$ACTIVITY" ] || { echo "找不到 $ACTIVITY"; exit 1; }

echo "== 放入 BoosterHome.kt =="
cp "$SRC_DIR/BoosterHome.kt" "$TARGET"
echo "   -> $TARGET"

echo "== 改 MainActivity 入口 =="
python3 - "$ACTIVITY" <<'PY'
import sys
p = sys.argv[1]
s = open(p, encoding='utf-8').read()

old_import = "import com.v2ray.ang.ui.mobile.main.component.MainScreen"
new_import = "import com.v2ray.ang.ui.mobile.main.component.BoosterHome"
if new_import not in s:
    if old_import in s:
        s = s.replace(old_import, new_import, 1)
    else:
        anchor = "import com.v2ray.ang.ui.mobile.main.component.MainDestination"
        s = s.replace(anchor, anchor + "\n" + new_import, 1)

old_call = "        MainScreen(mainViewModel, onAction, onNavigate)"
new_call = "        BoosterHome(mainViewModel, onAction, onNavigate)"
if new_call not in s:
    if old_call not in s:
        sys.exit("MainContent 里的 MainScreen 调用没找到，上游结构可能变了")
    s = s.replace(old_call, new_call, 1)

open(p, 'w', encoding='utf-8').write(s)
print("   MainContent -> BoosterHome")
PY

echo "== 校验 =="
grep -n "BoosterHome" "$ACTIVITY" | head -3
echo "首页替换完成"
