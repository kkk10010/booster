#!/usr/bin/env bash
# 把 v2rayNG 改成「一鍵加速 + 會員制」的 App
# 用法: API_BASE=http://1.2.3.4:8080 bash ui.sh <v2rayNG仓库根目录>
set -euo pipefail

REPO="${1:-upstream}"
SRC_DIR="$(cd "$(dirname "$0")" && pwd)"
API_BASE="${API_BASE:-http://127.0.0.1:8080}"
APP="$REPO/V2rayNG/app/src/main/java/com/v2ray/ang"
UI_PKG="$APP/ui/mobile/main/component"
API_PKG="$APP/booster"
ACTIVITY="$APP/ui/mobile/main/MainActivity.kt"

[ -f "$ACTIVITY" ] || { echo "找不到 $ACTIVITY"; exit 1; }

echo "== 放入首页与会员模块 =="
mkdir -p "$UI_PKG" "$API_PKG"
cp "$SRC_DIR/BoosterHome.kt" "$UI_PKG/BoosterHome.kt"
cp "$SRC_DIR/client/BoosterApi.kt" "$API_PKG/BoosterApi.kt"
cp "$SRC_DIR/client/BoosterStore.kt" "$API_PKG/BoosterStore.kt"
cp "$SRC_DIR/client/BoosterUi.kt" "$API_PKG/BoosterUi.kt"
python3 - "$SRC_DIR/client/BoosterConfig.kt" "$API_PKG/BoosterConfig.kt" "$API_BASE" <<'PY'
import sys
src, dst, base = sys.argv[1:4]
s = open(src, encoding='utf-8').read()
s = s.replace('"http://127.0.0.1:8080"', '"%s"' % base)
open(dst, 'w', encoding='utf-8').write(s)
print("   API_BASE =", base)
PY

echo "== 改 MainActivity 入口（先过会员闸门） =="
python3 - "$ACTIVITY" <<'PY'
import sys
p = sys.argv[1]
s = open(p, encoding='utf-8').read()

if "import com.v2ray.ang.booster.BoosterRoot" not in s:
    anchor = "import com.v2ray.ang.R"
    s = s.replace(anchor, anchor + "\nimport com.v2ray.ang.booster.BoosterRoot", 1)

old_call = "        MainScreen(mainViewModel, onAction, onNavigate)"
new_call = "        BoosterRoot(mainViewModel, onAction, onNavigate)"
old_call2 = "        BoosterHome(mainViewModel, onAction, onNavigate)"
if new_call not in s:
    if old_call in s:
        s = s.replace(old_call, new_call, 1)
    elif old_call2 in s:
        s = s.replace(old_call2, new_call, 1)
    else:
        sys.exit("MainContent 里的调用没找到，上游结构可能变了")

if "import com.v2ray.ang.ui.mobile.main.component.MainScreen" in s:
    s = s.replace("import com.v2ray.ang.ui.mobile.main.component.MainScreen\n", "", 1)
open(p, 'w', encoding='utf-8').write(s)
print("   MainContent -> BoosterRoot")
PY

echo "== 允许明文 HTTP（自建后端） =="
python3 - "$REPO/V2rayNG/app/src/main/AndroidManifest.xml" <<'PY'
import sys
p = sys.argv[1]
s = open(p, encoding='utf-8').read()
if 'android:usesCleartextTraffic' not in s:
    s = s.replace('<application', '<application\n        android:usesCleartextTraffic="true"', 1)
    open(p, 'w', encoding='utf-8').write(s)
    print("   usesCleartextTraffic=true")
else:
    print("   已存在")
PY

echo "== 校验 =="
grep -n "BoosterRoot" "$ACTIVITY" | head -3
echo "改造完成"
