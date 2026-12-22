# 在 Windows x64 上从源码构建 PBS R27 0.7.4 beta.1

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

## 验证设备库和预设

在 Dev 模式创建好环境后回到仓库根目录。以下测试检查 16 款机型的工具范围、喷嘴直径、边缘禁区、自动朝向、重新排盘和输出限制。若要读取本机预设，请先确认本机 Studio 来源，再将 `$env:PBS_TEST_STUDIO` 设置为实际的 `bambu-studio.exe` 完整路径。

```powershell
.\build\dev-env\Scripts\python.exe -E -s -B -X utf8 -m unittest discover -s src -p test_machines.py -v
.\build\dev-env\Scripts\python.exe -E -s -B -X utf8 -m unittest discover -s src -p test_devices07.py -v
.\build\dev-env\Scripts\python.exe -E -s -B -X utf8 -m unittest discover -s src -p test_nesting.py -v
```

- [machines.json](src/machines.json) 保留来源、机型 ID、可用边界和禁区。每款四种直径，按机型和直径计 64 组，选择工具位置后有 80 种选择。排盘在床边和禁区外另留 10 mm 项目余量。自动选面、套排和沿用旧盘位都要经过当前工具的边界检查。
- [catalog_profiles.py](src/catalog_profiles.py) 读取本机 BBL 配置，解析继承和引用，核对默认机型、喷嘴、工艺与耗材，并用 [preset_index.json](src/preset_index.json) 比对 Studio 回读结果。2.9.1.70 的默认预设应覆盖 60 组，2.9.2.65 增加 P3C 四组。核对实际内容，不能只看文件名或版本号。缺失或不匹配的新组合应保留几何排盘和逐件 STL，防炒面仅做几何提示。
- 已匹配的新组合只开放默认打印板和耗材的可编辑工程。升级索引前请用相应官方版本重新验证并在 Studio 打开工程，核对机型、喷嘴、打印板、耗材和逐件参数。此过程不扩大预切片许可范围。

## 验证打印安全流程

Dev 环境就绪后，在仓库根目录运行下面的测试。默认使用合成数据，依赖本机 Bambu Studio 的用例会跳过或只验证离线部分。要复核本机预设并执行临时切片，请先从[拓竹官网](https://bambulab.cn/zh-cn/download/studio)获取可信程序，核实安装位置后在当前 PowerShell 会话设置 `$env:PBS_TEST_STUDIO` 为 `bambu-studio.exe` 的完整路径，再执行相同命令。测试不向打印机发送任务。

```powershell
.\build\dev-env\Scripts\python.exe -E -s -B -X utf8 -m unittest discover -s src -p test_trustcheck.py -v
.\build\dev-env\Scripts\python.exe -E -s -B -X utf8 -m unittest discover -s src -p test_safety.py -v
.\build\dev-env\Scripts\python.exe -E -s -B -X utf8 -m unittest discover -s src -p test_spaghetti.py -v
.\build\dev-env\Scripts\python.exe -E -s -B -X utf8 -m unittest discover -s src -p test_pathcheck.py -v
```

- [trustcheck.py](src/trustcheck.py) 核对内置基准、导入模板、机型和耗材。已核对的系统预设来自 Bambu Studio 02.09.01.70。切片程序本身须由使用者核实来源。升级后如内容不同，请逐项检查继承关系、机控指令、温度、流量、回抽和两款机型的喷嘴配置，复跑测试。请勿仅替换摘要值以消除拦截。
- [spaghetti.py](src/spaghetti.py) 给出逐项建议，[safety.py](src/safety.py) 核对输出范围和实机确认，[pathcheck.py](src/pathcheck.py) 检查首层接触、路径边界、套排净距与不同件同层挤出干涉。首层小于 5 mm 的提醒来自项目经验。通过软件测试不能推断实际粘附、热变形或完整喷头运动安全。
- 用[打印安全试件](https://github.com/lift-897/PBS-R27/releases/download/v0.7.0-beta.1/PBS_R27_safety_demo.zip)检查封闭内腔、细高柱和大悬垂。确认「交互 3D」可定位风险，防炒面建议和腔顶支撑屏蔽默认关闭。可信模板缺少可验证的本机配置时应保留可编辑工程。受保护的机控项不符时应拒绝含机器设置的导出，已有排盘可另存纯 STL。不要为测试代勾实机确认项。

## 验证圆角孔与选面镂空

`shapely==2.1.2` 处理选面投影、挤出路径间距和截面抽样，`manifold3d==4.0.0` 负责三角网格的布尔运算。两者已列入 [requirements.txt](requirements.txt)。旧开发环境可再次运行 Dev 模式安装依赖。普通便携版用户无需手动安装。

创建开发环境后，在仓库根目录执行以下命令。测试使用生成的几何样件，无需原生装配或切片软件。

```powershell
.\build\dev-env\Scripts\python.exe -E -s -B -X utf8 -m unittest discover -s src -p test_round_bores.py -v
.\build\dev-env\Scripts\python.exe -E -s -B -X utf8 -m unittest discover -s src -p test_faceplan.py -v
.\build\dev-env\Scripts\python.exe -E -s -B -X utf8 -m unittest discover -s src -p test_meshcut.py -v
```

界面复核可用 [选面与圆角孔试件](https://github.com/lift-897/PBS-R27/releases/download/v0.7.0-beta.1/PBS_R27_face_demo.zip)。在侧板上分别试保留和去除圆角，在支架上拖动开孔并测试越界回退，在圆管上复核局部投影与对侧管壁。选面与改孔分开验证，STL 没有可供改孔的 STEP 参数曲面。

## 只编译桌面程序

```powershell
.\build-windows.ps1 -Mode App
```

输出位于 `build\App-<标识>\PBS R27\`，包括主程序、WebView2 DLL 和应用资源。此模式无需下载 CAD 依赖，**不含 Python 运行时和配置助手**，适合验证桌面壳编译。不能单独分发 EXE。

## 生成完整便携版

```powershell
.\build-windows.ps1 -Mode Portable
```

脚本依次构建主程序，在本次构建目录新建独立打包环境，生成 `runtime`，调用 `setup\Build.ps1 -AppDir` 编译配置助手，再以随包 Python 运行 `probe.py`。自测在临时目录检查样例分析、自动选面镂空、防炒面风险记录、排盘及可编辑 3MF，不连接打印机。通过后才生成并校验 ZIP。

- 解压目录位于 `build\Portable-<标识>\PBS R27\`。可运行其中的 `PBS-Setup.exe`，也可在环境就绪后启动 `PBS R27.exe`。
- 压缩包为 `outputs\PBS_R27_Beta_x64.zip`。成功构建会更新同名文件，需保留旧包时请先另存。
- 只分发最终 ZIP。每次打包使用独立子目录，防止旧任务或其他 Python 环境中的额外工具混入。关闭程序后可单独清理不需要的构建目录，保留仍在使用的应用和开发数据。

## 验证本机 AI 接入

使用刚构建的完整便携版运行时，避免从开发环境误载模块。在仓库根目录把示例路径换成本次构建的实际目录。测试脚本使用临时目录，MCP 测试默认在当前用户的 Documents 下创建测试目录，可通过 `PBS_TEST_ROOT` 指定专用的本地父目录。

```powershell
$appDir = 'D:\Apps\PBS R27'
$runtime = Join-Path $appDir 'runtime\python.exe'
& $runtime -I -B -X utf8 .\skills\test_bridge.py
& $runtime -I -B -X utf8 .\skills\test_mcp.py
$pbs = Join-Path $appDir 'skills\pbs-r27\scripts\pbs.ps1'
& $pbs doctor
& $pbs catalog --device a1-mini --diameter 0.4
& $pbs run --sample --device h2s --to plan
```

另用打包运行时执行 `-I -B -X utf8 skills/test_guided.py` 检查本地向导交接。测试脚本应正常退出。核对被拒绝的未授权读取、失效版本、修改后的模板和 GUI 副本交接。再用打包脚本查询机型并排盘，检查每次调用只返回所需 JSON。实机确认和上机文件不属于命令行或 MCP 能力。客户端设置见 [AI-SETUP.md](AI-SETUP.md)。

## 空间管理回归

在项目根目录分别执行 `python -B src/test_storage.py` 和 `python -B src/test_packstore.py`。两项使用临时目录，不读写真实任务。用两个相同示例验证按内容去重、独立恢复及清理范围。测试工作盘断开、原始文件变化、空间不足和归档中断时，务必使用测试副本。

## 准备 v0.7.4-beta.1 附件

在 src 下运行 `python -B -m unittest test_statics test_strict_official test_guard_limits test_pbs_update test_studio_open test_guided_desktop test_through_all`，在根目录运行 `setup/Test-Connect-PBS.ps1`。本地构建结果未进行 Windows 发布者签名。未授权时禁止上传。

发行包、README.pdf、PBS_R27_Skill.zip、PBS_R27_matrix.csv 与 SHA256SUMS.txt 应以实际发布页为准。先完成 ZIP，再将其名称、版本和 SHA-256 写入仓库根目录的 release-lock.json。维护者还要将本次面向用户的纯文本改动逐条写到 update-notes.json，版本需与标签一致。用 Git 中实际提交的 UTF-8、LF 字节计算该文件的 SHA-256，写入 release-lock.json 的 notesSha256 字段。release-lock.json 不打入 ZIP，避免循环引用。同步更新 setup/Connect-PBS.ps1 的固定标签及 CI 测试。草稿中检查无用户模型或凭据，附件通过校验后才发布不可变版本。新版本必须使用新标签。见 [下载校验](INTEGRITY.md)。

## 依赖与常见问题

- [Microsoft.Web.WebView2 1.0.3537.50](https://www.nuget.org/packages/Microsoft.Web.WebView2/1.0.3537.50) 由脚本从 NuGet 下载到 `build`，按固定 SHA-256 校验。校验失败请先检查网络，再移走损坏的缓存文件并重试。编译用 SDK 和用户机器上的 WebView2 运行时各自安装。前端沿用 `src/ui` 中的 Three.js r146 与 OrbitControls，许可见 `src/ui/three.txt`，不需要安装 Node.js。
- 若提示找不到匹配的 wheel，先核对 Python 版本、x64 架构及包源。主依赖固定版本，传递依赖由 pip 解析。便携版仅打包应用需要的模块，不能充当通用 Python 开发环境。
- 若便携版自测报告 `DLL load failed`，请核对 VC++ x64 运行库和完整的 `runtime\Lib\site-packages`。保留 `shapely.libs`、`manifold3d` 的二进制模块及其依赖 DLL，并随包保留相应的 `.dist-info\licenses`，详见 [NOTICE.md](NOTICE.md)。
- 若系统策略阻止 PowerShell 脚本，请核对源码和组织政策，并由管理员按本机规定授权。构建脚本不会修改执行策略。
