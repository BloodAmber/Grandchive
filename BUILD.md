# 从源码构建 Windows 便携版

本仓库提供 Grandchive 的应用源码。构建以 Windows x64 为目标，使用固定版本的第三方运行库。模型权重、OpenSearch、Neo4j、Java、Python、LibreOffice 等运行文件来自本项目的[0.1.00 基础发行包](https://github.com/BloodAmber/Grandchive/releases/download/v0.1.00/Grandchive-0.1.00-Windows-x64.zip)。恢复脚本会核对完整 SHA-256，仅导入依赖文件，启动器、后端和网页由本地源码编译。此流程不从零编译第三方依赖。

## 开发环境

在短路径下克隆仓库。请在全新的开发目录工作，避免在使用中的便携目录运行构建脚本。

- Windows 10 或 11 x64、PowerShell、Python 3.11 或更高版本（命令为 python.exe）、Node.js 22 或更高版本及 npm。
- Go 1.26.12 放在 PATH 中，或解压到 `wk-portable/tools/go`。
- [WinLibs MinGW-w64](https://winlibs.com/) x64 UCRT POSIX SEH，GCC 16.2.0。将 mingw64 目录解压到 `wk-portable/tools/mingw64`，确保 bin 中有 gcc、g++ 和 windres。其他版本需要同步调整 backend.ps1 的 GCC 路径。
- 首次构建需要下载 Go 模块、前端依赖和 AnyDoc 0.2.5 Windows x64 wheel。恢复脚本按 SHA-256 校验 wheel 后解压到包内 Python。开发脚本会临时使用一个空闲盘符 W 至 Z，以兼容中文路径，任务结束时解除映射。

## 构建

把上面链接的 0.1.00 基础包保存到仓库根目录，在该目录执行以下命令。使用独立 PowerShell 进程，让每一步的工具环境互不影响。

```powershell
Set-Location wk-portable
python.exe -B -X utf8 prepare_runtime.py ../Grandchive-0.1.00-Windows-x64.zip
powershell.exe -NoProfile -File ./dev.ps1 launcher
powershell.exe -NoProfile -File ./dev.ps1 backend
powershell.exe -NoProfile -File ./dev.ps1 web
powershell.exe -NoProfile -File ./dev.ps1 check
powershell.exe -NoProfile -File ./dev.ps1 package
```

`release/Grandchive` 是打包用的干净目录。把 outputs 里的 ZIP 解压到另一个目录测试。不要在构建树里运行程序，避免生成个人数据库和密钥。

## 修改与验证

便携版通过 DocReader 注册本地 AnyDoc，仅负责 Word。旧格式转换由独立的 Python 工作进程直接加载 LibreOfficeKit DLL。构建脚本排除办公应用启动器，运行时不需要系统 Office、Python 或网络连接。原版 0.1.00 的现有构建树可单独运行 `python.exe -B document_runtime.py` 补齐 AnyDoc。

在 wk-portable 下使用构建好的便携版运行 `release\Grandchive\runtime\python\python.exe -B -X utf8 tests\document_parsers.py`。测试使用合成样本和上游测试文件，不访问个人数据。

- `wk-review/frontend` 是 Vue 源码，`wk-review/internal` 和 `wk-review/cmd/server` 是后端。上游接口和数据库持有独立版本。便携版显示版本来自 `wk-portable/VERSION`，发布时同步修改 launcher.rc。
- `wk-portable/release/Grandchive/app` 的 Python 源码包含便携版文档解析和向量服务。启动器只运行包内的 Python。原始模型权重和可选重建过程见 embedding 下的脚本及[来源说明](wk-portable/release/Grandchive/licenses/SOURCES.md)。
- `branding/generate.py` 使用 Pillow 与 PyMuPDF 从 SVG 生成图标。正常构建直接使用仓库内的图标。桌面和托盘共用字母 A 的图案，网页保留徽章。
- `tests/grandchive_icons.py` 检查两个 Windows 资源组，`tests/dual_package.py` 在隔离目录测试两种向量模型和检索。测试需要 Python 的 requests 和 Pillow。网页测试另需在 tools/ui-test 中执行 npm ci，将 WK_CHROME 设为开发机的无头 Chromium 可执行文件路径。
- `tests/document_integration.py` 解压新构建的 ZIP，在独立端口验证解析引擎注册、旧版 Office 导入、扫描 PDF 本地 OCR、关键词及向量检索和重启。运行时要使用本次构建的压缩包路径，并为临时副本预留约 3 GB。

```powershell
. ./buildenv.ps1
$archive = '../outputs/Grandchive-0.1.01-Windows-x64.zip'
python.exe -B -X utf8 tests/grandchive_icons.py $archive
python.exe -B -X utf8 -u tests/document_integration.py $archive
python.exe -B -X utf8 -u tests/dual_package.py $archive
python.exe -B -X utf8 -u tests/portable_models.py $archive --brand-ui
```

## 上游与分发

上游快照见 [Tencent WeKnora f2a2462](https://github.com/Tencent/WeKnora/tree/f2a246292687a1c16ef0e82e011f714ca50d3679)。保留了应用及其嵌入文档，未引入上游的 GitHub 自动化工作流、官网演示视频和大幅截图。运行依赖的许可和对应源码说明随正式版一并提供。
