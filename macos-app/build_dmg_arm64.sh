#!/usr/bin/env bash
set -euo pipefail

# 错题星航工作台 Mac 版 (Apple Silicon arm64) 一键构建 .app + .dmg 脚本
# 内置独立 CPython 3.12 + 精简 .venv + MinerU 4.3 basic (MinerU-4_models_torch) 离线免下载模型组

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
BACKEND_DIR="$ROOT_DIR/backend"
FRONTEND_DIR="$ROOT_DIR/frontend"
BUILD_DIR="$SCRIPT_DIR/build"
DIST_DIR="$ROOT_DIR/dist"

APP_VERSION="0.2.0"
APP_NAME="错题星航工作台 Mac版"
APP_BUNDLE="$BUILD_DIR/${APP_NAME}.app"
RES_DIR="$APP_BUNDLE/Contents/Resources"
DMG_NAME="错题星航工作台_Mac版_v${APP_VERSION}_M芯片_arm64.dmg"
DMG_PATH="$DIST_DIR/$DMG_NAME"

# 可通过环境变量覆盖模型源路径，默认仅打入 858MB 小模型组（绝不打入 1.2B GGUF）
MINERU_TORCH_SRC="${MINERU_TORCH_SRC:-$HOME/.mineru/models/MinerU-4_models_torch}"
# 是否顺带清理 .venv 内体积较大的 docling 缓存/测试数据（保留 mineru 与全部核心依赖）
STRIP_DOCLING_CACHE="${STRIP_DOCLING_CACHE:-1}"

HOST_PY="$(command -v python3 || echo /usr/bin/python3)"

cleanup_build() {
  if [ -d "$BUILD_DIR" ]; then
    echo "==> 清理临时构建目录 $BUILD_DIR 释放空间..."
    chmod -R u+w "$BUILD_DIR" 2>/dev/null || true
    rm -rf "$BUILD_DIR"
  fi
}

echo "==> [0/8] 前置检查..."
if [ ! -d "$BACKEND_DIR/.venv" ]; then
  echo "❌ 未找到后端虚拟环境：$BACKEND_DIR/.venv" >&2
  exit 1
fi
if [ ! -d "$MINERU_TORCH_SRC" ]; then
  echo "❌ 未找到 MinerU 4.3 basic 小模型目录：$MINERU_TORCH_SRC" >&2
  echo "   请先确认 ~/.mineru/models/MinerU-4_models_torch 已就绪，或通过 MINERU_TORCH_SRC 指定路径。" >&2
  exit 1
fi

echo "==> [1/8] 构建前端静态产物 (npm run build)..."
(
  cd "$FRONTEND_DIR"
  npm run build
)
if [ ! -f "$FRONTEND_DIR/dist/index.html" ]; then
  echo "❌ 前端构建失败：未生成 $FRONTEND_DIR/dist/index.html" >&2
  exit 1
fi

echo "==> [2/8] 清理并初始化 .app 目录结构..."
rm -rf "$BUILD_DIR"
mkdir -p "$APP_BUNDLE/Contents/MacOS" \
         "$RES_DIR/backend/app" \
         "$RES_DIR/frontend/dist" \
         "$RES_DIR/python" \
         "$RES_DIR/mineru_models" \
         "$RES_DIR/lib" \
         "$DIST_DIR"

echo "==> [3/8] 编译 Apple Silicon (arm64) 原生 Swift 桌面壳..."
swiftc -O -target arm64-apple-macos13.0 \
  -framework Cocoa -framework WebKit \
  "$SCRIPT_DIR/native/WrongQuestionMac.swift" \
  -o "$APP_BUNDLE/Contents/MacOS/WrongQuestionMac"

echo "==> [4/8] 生成应用图标 (AppIcon.icns) 与 Info.plist..."
ICON_SWIFT="$BUILD_DIR/gen_icon.swift"
cat > "$ICON_SWIFT" <<'EOF'
import Cocoa
import CoreGraphics

let w = 1024, h = 1024
let cs = CGColorSpaceCreateDeviceRGB()
let ctx = CGContext(
    data: nil,
    width: w,
    height: h,
    bitsPerComponent: 8,
    bytesPerRow: 0,
    space: cs,
    bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
)!
let rect = CGRect(x: 48, y: 48, width: 928, height: 928)
let path = CGPath(roundedRect: rect, cornerWidth: 210, cornerHeight: 210, transform: nil)
ctx.addPath(path)
ctx.clip()

let colors = [
    CGColor(colorSpace: cs, components: [0.235, 0.220, 0.780, 1.0])!,
    CGColor(colorSpace: cs, components: [0.388, 0.400, 0.945, 1.0])!,
    CGColor(colorSpace: cs, components: [0.055, 0.647, 0.914, 1.0])!
] as CFArray
let grad = CGGradient(colorsSpace: cs, colors: colors, locations: [0.0, 0.55, 1.0])!
ctx.drawLinearGradient(grad, start: CGPoint(x: 0, y: 1024), end: CGPoint(x: 1024, y: 0), options: [])

let nsCtx = NSGraphicsContext(cgContext: ctx, flipped: false)
NSGraphicsContext.saveGraphicsState()
NSGraphicsContext.current = nsCtx
let attrs: [NSAttributedString.Key: Any] = [
    .font: NSFont.systemFont(ofSize: 510, weight: .bold),
    .foregroundColor: NSColor.white
]
let text = "错" as NSString
let tsz = text.size(withAttributes: attrs)
text.draw(at: NSPoint(x: (1024 - tsz.width) / 2, y: (1024 - tsz.height) / 2 + 24), withAttributes: attrs)
NSGraphicsContext.restoreGraphicsState()

let cgImg = ctx.makeImage()!
let rep = NSBitmapImageRep(cgImage: cgImg)
let png = rep.representation(using: .png, properties: [:])!
try! png.write(to: URL(fileURLWithPath: CommandLine.arguments[1]))
EOF
swift "$ICON_SWIFT" "$BUILD_DIR/icon_1024.png"

"$HOST_PY" - "$BUILD_DIR/icon_1024.png" "$RES_DIR/AppIcon.icns" <<'PYEOF'
import struct, sys
from pathlib import Path
png = Path(sys.argv[1]).read_bytes()
chunk = b"ic10" + struct.pack(">I", len(png) + 8) + png
icns = b"icns" + struct.pack(">I", len(chunk) + 8) + chunk
Path(sys.argv[2]).write_bytes(icns)
PYEOF

cat > "$APP_BUNDLE/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key>
  <string>${APP_NAME}</string>
  <key>CFBundleDisplayName</key>
  <string>${APP_NAME}</string>
  <key>CFBundleIdentifier</key>
  <string>com.guodu.wrongquestion.mac</string>
  <key>CFBundleVersion</key>
  <string>${APP_VERSION}</string>
  <key>CFBundleShortVersionString</key>
  <string>${APP_VERSION}</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleExecutable</key>
  <string>WrongQuestionMac</string>
  <key>CFBundleIconFile</key>
  <string>AppIcon</string>
  <key>LSMinimumSystemVersion</key>
  <string>13.0</string>
  <key>LSArchitecturePriority</key>
  <array>
    <string>arm64</string>
  </array>
  <key>NSHighResolutionCapable</key>
  <true/>
  <key>NSLocalNetworkUsageDescription</key>
  <string>用于局域网内提供错题收集 H5 服务，方便学生与家长手机扫码上传错题图片。</string>
  <key>NSAppTransportSecurity</key>
  <dict>
    <key>NSAllowsLocalNetworking</key>
    <true/>
  </dict>
</dict>
</plist>
EOF

echo "==> [5/8] 组装后端代码、前端产物、便携 CPython 3.12、裁剪 .venv 与离线 MinerU 模型..."
# 5.1 拷贝 backend/app 与 frontend/dist（绝不拷贝 data/app.db、settings.json 或任何个人数据/API Key）
rsync -a \
  --exclude='__pycache__' \
  --exclude='*.pyc' \
  --exclude='*.pyo' \
  --exclude='.DS_Store' \
  "$BACKEND_DIR/app/" "$RES_DIR/backend/app/"

rsync -a \
  --exclude='.DS_Store' \
  "$FRONTEND_DIR/dist/" "$RES_DIR/frontend/dist/"

# 5.2 解析 .venv/bin/python 真实指向的独立 CPython 3.12 运行时并拷入 Resources/python/
REAL_PY="$("$HOST_PY" -c 'import os, sys; print(os.path.realpath(sys.argv[1]))' "$BACKEND_DIR/.venv/bin/python")"
if [ ! -x "$REAL_PY" ]; then
  echo "❌ 无法解析 .venv/bin/python 的真实解释器路径：$REAL_PY" >&2
  exit 1
fi
CPYTHON_ROOT="$(cd "$(dirname "$REAL_PY")/.." && pwd)"
PY_BASENAME="$(basename "$REAL_PY")"
echo "    检测到独立 CPython 运行时: $CPYTHON_ROOT ($PY_BASENAME)"

rsync -a \
  --exclude='__pycache__' \
  --exclude='*.pyc' \
  --exclude='*.pyo' \
  --exclude='.DS_Store' \
  --exclude='lib/python3.12/test' \
  --exclude='lib/python3.12/idlelib' \
  --exclude='lib/python3.12/turtledemo' \
  "$CPYTHON_ROOT/" "$RES_DIR/python/"

# 5.3 拷贝并裁剪 .venv（清理缓存与测试包，保留 mineru 及核心依赖）
RSYNC_VENV_EXCLUDES=(
  --exclude='__pycache__'
  --exclude='*.pyc'
  --exclude='*.pyo'
  --exclude='.DS_Store'
  --exclude='.pytest_cache'
  --exclude='lib/python3.12/site-packages/pytest*'
  --exclude='lib/python3.12/site-packages/_pytest'
  --exclude='lib/python3.12/site-packages/pip*'
)
if [ "$STRIP_DOCLING_CACHE" = "1" ]; then
  RSYNC_VENV_EXCLUDES+=(
    --exclude='lib/python3.12/site-packages/docling_ibm_models/resources/cache'
    --exclude='lib/python3.12/site-packages/docling/models/cache'
    --exclude='lib/python3.12/site-packages/rapidocr/models/*.tar'
  )
fi
rsync -a "${RSYNC_VENV_EXCLUDES[@]}" "$BACKEND_DIR/.venv/" "$RES_DIR/backend/.venv/"

# 5.4 重写 .venv/bin/python* 为相对软链，重写 pyvenv.cfg 与脚本 shebang，彻底清除宿主机用户路径
VENV_BIN="$RES_DIR/backend/.venv/bin"
rm -f "$VENV_BIN/python" "$VENV_BIN/python3" "$VENV_BIN/python3.12"
ln -s "../../../python/bin/${PY_BASENAME}" "$VENV_BIN/python"
ln -s "python" "$VENV_BIN/python3"
ln -s "python" "$VENV_BIN/python3.12"

cat > "$RES_DIR/backend/.venv/pyvenv.cfg" <<'EOF'
home = ../../python/bin
implementation = CPython
version_info = 3.12
include-system-site-packages = false
prompt = wrong-question-h5
EOF

"$HOST_PY" - "$VENV_BIN" <<'PYEOF'
import os, sys
from pathlib import Path

venv_bin = Path(sys.argv[1])
rewritten = 0
for p in venv_bin.iterdir():
    if p.is_symlink() or not p.is_file():
        continue
    try:
        raw = p.read_bytes()
    except OSError:
        continue
    if not raw.startswith(b"#!"):
        continue
    nl = raw.find(b"\n")
    if nl == -1:
        continue
    first = raw[:nl]
    if b"python" in first and (b"/Users/" in first or b"/home/" in first or b"/.venv/" in first):
        p.write_bytes(b"#!/usr/bin/env python3" + raw[nl:])
        os.chmod(p, 0o755)
        rewritten += 1
print(f"    已迁移 .venv/bin 脚本 shebang: {rewritten} 个")
PYEOF

# 清理 .venv 内可能残留的 __pycache__ / *.pyc
find "$RES_DIR/backend/.venv" -type d -name "__pycache__" -prune -exec rm -rf {} + 2>/dev/null || true
find "$RES_DIR/backend/.venv" -type f \( -name "*.pyc" -o -name "*.pyo" \) -delete 2>/dev/null || true

# 5.5 仅拷贝 MinerU 4.3 basic 小模型组（MinerU-4_models_torch，约 858MB），不打入 1.2B GGUF
echo "    拷贝 MinerU-4_models_torch 离线模型组..."
rsync -a \
  --exclude='.DS_Store' \
  --exclude='.locks' \
  "$MINERU_TORCH_SRC/" "$RES_DIR/mineru_models/MinerU-4_models_torch/"

echo "==> [6/8] 扫描并修复便携 Python / .venv 二进制非系统 dylib 路径..."
"$HOST_PY" - "$RES_DIR/python" "$RES_DIR/backend/.venv" "$RES_DIR/lib" <<'PYEOF'
import os, shutil, subprocess, sys
from pathlib import Path

scan_roots = [Path(sys.argv[1]), Path(sys.argv[2])]
lib_dir = Path(sys.argv[3])
lib_dir.mkdir(parents=True, exist_ok=True)

MACH_MAGICS = {
    b"\xcf\xfa\xed\xfe",  # MH_MAGIC_64
    b"\xfe\xed\xfa\xcf",  # MH_CIGAM_64
    b"\xca\xfe\xba\xbe",  # FAT_MAGIC
    b"\xbe\xba\xfe\xca",  # FAT_CIGAM
}

def is_macho(p: Path) -> bool:
    if p.is_symlink() or not p.is_file():
        return False
    try:
        with p.open("rb") as f:
            return f.read(4) in MACH_MAGICS
    except OSError:
        return False

def get_non_system_deps(macho: Path) -> list[str]:
    r = subprocess.run(["otool", "-L", str(macho)], capture_output=True, text=True)
    if r.returncode != 0:
        return []
    deps = []
    for line in r.stdout.splitlines()[1:]:
        dep = line.strip().split(" (", 1)[0]
        if not dep:
            continue
        if dep.startswith(("/usr/lib/", "/System/Library/", "@rpath/", "@loader_path/", "@executable_path/")):
            continue
        if dep.startswith(("/opt/homebrew/", "/usr/local/", "/Users/")):
            deps.append(dep)
    return deps

targets: list[Path] = []
for root in scan_roots:
    if not root.exists():
        continue
    for p in root.rglob("*"):
        if p.is_symlink() or not p.is_file():
            continue
        if p.suffix in (".so", ".dylib") or p.parent.name == "bin":
            if is_macho(p):
                targets.append(p)

copied_libs: dict[str, Path] = {}
fixed_refs = 0
queue: list[Path] = list(targets)

while queue:
    target = queue.pop(0)
    deps = get_non_system_deps(target)
    if not deps:
        continue
    try:
        os.chmod(target, os.stat(target).st_mode | 0o200)
    except OSError:
        pass
    for dep in deps:
        src = Path(dep)
        if not src.exists():
            # 回退按库名在 Homebrew 目录查找
            cand = Path("/opt/homebrew/lib") / src.name
            if cand.exists():
                src = cand
            else:
                matches = list(Path("/opt/homebrew/opt").glob(f"*/lib/{src.name}"))
                if matches:
                    src = matches[0]
                else:
                    continue
        real_src = src.resolve()
        lib_name = real_src.name
        dst_lib = lib_dir / lib_name
        if lib_name not in copied_libs:
            shutil.copy2(real_src, dst_lib)
            os.chmod(dst_lib, 0o755)
            subprocess.run(["install_name_tool", "-id", f"@loader_path/{lib_name}", str(dst_lib)], capture_output=True)
            copied_libs[lib_name] = dst_lib
            queue.append(dst_lib)
        rel_dir = os.path.relpath(lib_dir, target.parent)
        new_ref = f"@loader_path/{lib_name}" if rel_dir == "." else f"@loader_path/{rel_dir}/{lib_name}"
        res = subprocess.run(["install_name_tool", "-change", dep, new_ref, str(target)], capture_output=True)
        if res.returncode == 0:
            fixed_refs += 1

print(f"    已扫描 Mach-O {len(targets)} 个，打包非系统 dylib {len(copied_libs)} 个，修复引用 {fixed_refs} 处")
PYEOF

echo "==> [7/8] 执行 Apple Silicon Ad-Hoc 代码签名..."
codesign --force --deep --sign - "$APP_BUNDLE"

echo "==> [8/8] 封装 DMG 镜像 ($DMG_NAME)..."
DMG_STAGE="$BUILD_DIR/dmg_stage"
rm -rf "$DMG_STAGE" "$DMG_PATH"
mkdir -p "$DMG_STAGE"
cp -R "$APP_BUNDLE" "$DMG_STAGE/"
ln -s /Applications "$DMG_STAGE/Applications"

cat > "$DMG_STAGE/安装与首次打开说明.txt" <<EOF
错题星航工作台 Mac 版 v${APP_VERSION}（Apple Silicon M 芯片原生版 · 内置 MinerU 4.3 离线版）

安装方法：
1. 将「${APP_NAME}.app」拖入右侧的「Applications（应用程序）」文件夹。
2. 首次打开如提示“无法验证开发者”，请在访达中右键点击应用 → 选择「打开」→ 再点「打开」，
   或前往「系统设置 → 隐私与安全性」点击「仍要打开」。
3. 若系统弹窗请求访问“本地网络”，请点击「允许」，以便学生/家长手机在同一 Wi-Fi 下扫码上传错题。

开箱即用说明：
- 已内置独立 Python 3.12 运行时与 MinerU 4.3 basic 离线小模型组（0 Token，免下载模型即可直接切题与拆教辅）。
- 您的题库数据与配置保存在本机：~/Library/Application Support/WrongQuestionH5/data
- 如需 AI 错因深度诊断、举一反三变式题或命题者剖析，可在应用内「设置」页填入您自己的 API Key。
EOF

hdiutil create -volname "${APP_NAME} (M芯片)" \
  -srcfolder "$DMG_STAGE" \
  -ov -format UDZO \
  "$DMG_PATH"

cleanup_build

echo "✅ DMG 构建完成: $DMG_PATH"
ls -lh "$DMG_PATH"
