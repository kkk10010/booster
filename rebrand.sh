#!/usr/bin/env bash
# 把 v2rayNG 源码改造成自己的加速器壳：换包名、换名字、换图标、换版本号。
# 用法: APP_ID=com.speedcat.boost APP_NAME=極速加速器 bash rebrand.sh <v2rayNG仓库根目录>
set -euo pipefail

REPO="${1:-upstream}"
APP_ID="${APP_ID:-com.speedcat.boost}"
APP_NAME="${APP_NAME:-極速加速器}"
VERSION_NAME="${VERSION_NAME:-1.0.0}"
VERSION_CODE="${VERSION_CODE:-10000}"
BRAND_COLOR="${BRAND_COLOR:-#FF7A18}"

GRADLE="$REPO/V2rayNG/app/build.gradle.kts"
RES="$REPO/V2rayNG/app/src/main/res"

[ -f "$GRADLE" ] || { echo "找不到 $GRADLE，参数应指向 v2rayNG 仓库根目录"; exit 1; }
[ -d "$RES" ] || { echo "找不到资源目录 $RES"; exit 1; }

echo "== 1/5 包名 + 版本号 =="
python3 - "$GRADLE" "$APP_ID" "$VERSION_NAME" "$VERSION_CODE" <<'PY'
import re, sys
path, app_id, ver, code = sys.argv[1:5]
s = open(path, encoding='utf-8').read()
before = s
s = s.replace('applicationId = "com.v2ray.ang"', f'applicationId = "{app_id}"')
s = re.sub(r'versionCode = \d+', f'versionCode = {code}', s, count=1)
s = re.sub(r'versionName = "[^"]*"', f'versionName = "{ver}"', s, count=1)
s = s.replace('"v2rayNG_${versionName}${distributionSuffix}_${abi}.apk"',
              '"Booster_${versionName}${distributionSuffix}_${abi}.apk"')
if 'applicationId = "com.v2ray.ang"' in s:
    sys.exit("applicationId 替换失败，上游结构可能变了")
open(path, 'w', encoding='utf-8').write(s)
print("   applicationId ->", app_id, "| versionName ->", ver, "| versionCode ->", code)
PY

echo "== 2/5 应用名（全部语言） =="
python3 - "$RES" "$APP_NAME" <<'PY'
import glob, os, re, sys
res, name = sys.argv[1:3]
n = 0
for f in glob.glob(os.path.join(res, 'values*', 'strings.xml')):
    s = open(f, encoding='utf-8').read()
    new, k = re.subn(r'(<string name="app_name"[^>]*>)[^<]*(</string>)',
                     lambda m: m.group(1) + name + m.group(2), s)
    if k:
        open(f, 'w', encoding='utf-8').write(new)
        n += k
print(f"   改了 {n} 个 strings.xml")
PY

echo "== 3/5 图标 =="
python3 "$(dirname "$0")/icon.py" "$RES"

echo "== 4/5 自适应图标底色 =="
cat > "$RES/values/ic_launcher_background.xml" <<XML
<?xml version="1.0" encoding="utf-8"?>
<resources>
    <color name="ic_launcher_background">$BRAND_COLOR</color>
</resources>
XML
echo "   -> $BRAND_COLOR"

echo "== 5/5 校验 =="
grep -n 'applicationId = ' "$GRADLE" | head -3
grep -rn 'app_name' "$RES/values/strings.xml" | head -1
echo "改造完成：$APP_NAME ($APP_ID) v$VERSION_NAME"
