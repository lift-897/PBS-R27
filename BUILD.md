# 在 Windows x64 上从源码构建 PBS R27 0.5.0 beta.1

在源代码根目录打开 PowerShell 5.1 或 7。三个模式互相独立，选择符合目的的一项即可。脚本只把依赖安装到仓库内的虚拟环境，不修改系统 Python。

## 准备环境

1. 安装标准版 [CPython 3.13 x64](https://www.python.org/downloads/windows/)，包括 pip、venv 和 Python 启动器。请使用普通的 Windows 安装程序，保留完整标准库和 DLL。当前打包逻辑使用 `python313.dll`，不支持免 GIL 版、嵌入式版或其他 Python 小版本。
2. 运行几何模块需要 [Visual C++ v14 x64 运行库](https://learn.microsoft.com/zh-cn/cpp/windows/latest-supported-vc-redist?view=msvc-170)。桌面应用还需 [.NET Framework 4.8 或 4.8.1](https://dotnet.microsoft.com/zh-cn/download/dotnet-framework/net48) 和 [WebView2 常青运行时](https://developer.microsoft.com/zh-cn/microsoft-edge/webview2/#download)。脚本通过 Windows 的 `Framework64\v4.0.30319\csc.exe` 编译。
3. 初次下载依赖需联网。建议在本机较短的可写目录构建，给依赖、输出和压缩包留足空间。若没有 `py` 启动器，脚本会尝试当前 `python.exe`。也可在命令末尾添加 `-Python '本机完整路径\python.exe'`。

## 运行开发版

```powershell
.\build-windows.ps1 -Mode Dev
```

脚本在 `build\dev-env` 创建或复用独立环境，安装 [requirements.txt](requirements.txt)，运行 `pip check` 后启动 `src\server.py`。复制终端显示的完整 `http://127.0.0.1:端口/随机路径/` 到本机浏览器，每次启动地址都会变化。按 Ctrl+C 停止。开发数据单独保存在 `build\dev-data`，不要分享这个目录。

点击「试用示例」，确认显示 2 款、3 件，点击「自动排盘」应得到 1 盘。浏览器模式可测试几何分析和可编辑工程，原生窗口和文件选择行为请用完整桌面版复核。普通 STEP / STL 与示例无需安装 SOLIDWORKS。读取原生装配需本机授权版 SOLIDWORKS，导出切片文件需另装 Bambu Studio。

## 验证圆角孔与选面镂空

0.5 版增加两个直接依赖。`shapely==2.1.2` 处理选面投影、间距和截面抽样，`manifold3d==4.0.0` 负责三角网格的布尔运算。两者已列入 [requirements.txt](requirements.txt)。旧开发环境可再次运行 Dev 模式安装依赖。普通便携版用户无需手动安装。

创建开发环境后，在仓库根目录执行以下命令。测试使用生成的几何样件，无需原生装配或切片软件。

```powershell
.\build\dev-env\Scripts\python.exe -E -s -B -X utf8 -m unittest discover -s src -p test_round_bores.py -v
.\build\dev-env\Scripts\python.exe -E -s -B -X utf8 -m unittest discover -s src -p test_faceplan.py -v
.\build\dev-env\Scripts\python.exe -E -s -B -X utf8 -m unittest discover -s src -p test_meshcut.py -v
```

界面复核可用 [选面与圆角孔试件](https://github.com/lift-897/PBS-R27/releases/download/v0.5.0-beta.1/PBS_R27_face_demo.zip)。在侧板上分别试保留和去除圆角，在支架上拖动开孔并测试越界回退，在圆管上复核局部投影与对侧管壁。选面与改孔分开验证，STL 没有可供改孔的 STEP 参数曲面。

## 只编译桌面程序

```powershell
.\build-windows.ps1 -Mode App
```

输出位于 `build\App-<标识>\PBS R27\`，包括主程序、WebView2 DLL 和应用资源。此模式无需下载 CAD 依赖，**不含 Python 运行时和配置助手**，适合验证桌面壳编译。不能单独分发 EXE。

## 生成完整便携版

```powershell
.\build-windows.ps1 -Mode Portable
```

脚本依次构建主程序，在本次构建目录新建独立打包环境，生成 `runtime`，调用 `setup\Build.ps1 -AppDir` 编译配置助手，再以随包 Python 运行 `probe.py`。自测在临时目录检查样例分析、自动选面镂空、防炒面风险记录、排盘及可编辑 3MF，不连接打印机。通过后才生成并校验 ZIP。独立试件 ZIP、发布页的安装单 PDF 和校验清单需单独准备。

- 解压目录位于 `build\Portable-<标识>\PBS R27\`。可运行其中的 `PBS-Setup.exe`，也可在环境就绪后启动 `PBS R27.exe`。
- 压缩包为 `outputs\PBS_R27_Beta_x64.zip`。成功构建会更新同名文件，需保留旧包时请先另存。
- 只分发最终 ZIP。每次打包使用独立子目录，防止旧任务或其他 Python 环境中的额外工具混入。关闭程序后可单独清理不需要的构建目录，保留仍在使用的应用和开发数据。

## 依赖与常见问题

- [Microsoft.Web.WebView2 1.0.3537.50](https://www.nuget.org/packages/Microsoft.Web.WebView2/1.0.3537.50) 由脚本从 NuGet 下载到 `build`，按固定 SHA-256 校验。校验失败请先检查网络，再移走损坏的缓存文件并重试。编译用 SDK 和用户机器上的 WebView2 运行时各自安装。前端沿用 `src/ui` 中的 Three.js r146 与 OrbitControls，许可见 `src/ui/three.txt`，不需要安装 Node.js。
- 若提示找不到匹配的 wheel，先核对 Python 版本、x64 架构及包源。主依赖固定版本，传递依赖由 pip 解析。便携版仅打包应用需要的模块，不能充当通用 Python 开发环境。
- 若便携版自测报告 `DLL load failed`，请核对 VC++ x64 运行库和完整的 `runtime\Lib\site-packages`。保留 `shapely.libs`、`manifold3d` 的二进制模块及其依赖 DLL，并随包保留相应的 `.dist-info\licenses`，详见 [NOTICE.md](NOTICE.md)。
- 若系统策略阻止 PowerShell 脚本，请核对源码和组织政策，并由管理员按本机规定授权。构建脚本不会修改执行策略。
