# PBS R27 0.6.0 beta.1 · 交给本机 AI 的安装说明

[Windows x64 发布页与校验文件](https://github.com/lift-897/PBS-R27/releases/tag/v0.6.0-beta.1) · [安装单 PDF](https://github.com/lift-897/PBS-R27/releases/download/v0.6.0-beta.1/PBS_R27_AI_Setup.pdf) · [图文手册](https://github.com/lift-897/PBS-R27/releases/download/v0.6.0-beta.1/README.pdf) · [本版操作说明](https://github.com/lift-897/PBS-R27/blob/v0.6.0-beta.1/src/guide.txt)

仅在电脑主人明确要求时执行。需要本机 Windows 交互桌面、文件操作和启动程序的权限。普通聊天 AI 只能解释步骤。PDF 和此文档不会自行执行程序。

## 可复制给 AI 的话

> 请在这台 Windows 电脑上安装 PBS R27 0.6.0 beta.1。从 https://github.com/lift-897/PBS-R27/releases/tag/v0.6.0-beta.1 获取 Windows x64 便携包与 SHA256SUMS.txt，核对来源和校验值。完整解压到当前用户可写的新目录，再运行 PBS-Setup.exe --setup。遇到许可、管理员授权或重启时请让我确认。读取本次 JSON 报告，告诉我装在哪里、哪些功能已验证、哪些还缺软件。请保留旧项目和打印设置，不上传模型，不代替我确认实机条件或导出上机文件，不发送打印任务。

## 执行流程

1. 确认系统为 Windows 10 / 11 x64。使用用户提供的可信内测包，或从 `lift-897/PBS-R27` 的 `v0.6.0-beta.1` 下载 [PBS_R27_Beta_x64.zip](https://github.com/lift-897/PBS-R27/releases/download/v0.6.0-beta.1/PBS_R27_Beta_x64.zip) 和 [SHA256SUMS.txt](https://github.com/lift-897/PBS-R27/releases/download/v0.6.0-beta.1/SHA256SUMS.txt)。自动生成的 Source code 包只含源码。
2. 核实发布账号和版本。使用 PowerShell 的 `Get-FileHash -Algorithm SHA256 -LiteralPath $zip` 读取 ZIP 的 SHA-256，与同一发布页校验清单中的 ZIP 行核对。若来源不明、校验不符或被安全策略拦截，请停止并交给用户核实。保留系统防护。升级前请用户保存任务并关闭旧版本。
3. 使用 `Expand-Archive -LiteralPath $zip -DestinationPath $newDir` 完整解压到全新的本地目录。两个变量都使用实际绝对路径。建议在当前用户的 `%LOCALAPPDATA%\Programs` 下创建一个版本目录。确认 `PBS R27` 内有 `PBS-Setup.exe`、`PBS R27.exe`、`probe.py`、`app`、`runtime` 和同级 DLL。
4. 记下开始时间，以普通用户身份在该目录运行 **PBS-Setup.exe --setup**，保持交互窗口可见。仅等待配置助手本身退出，主窗口应继续运行。组件缺失时，助手会先询问，再从微软官网下载并检查发布者签名。系统授权、许可和重启由电脑主人决定。如仅需诊断，使用 **PBS-Setup.exe --check**，不会安装组件、写桌面快捷方式或打开正式主窗口。
5. 检查配置助手退出码与本次的 `%LOCALAPPDATA%\SWPrintStudio\Setup\last-result.json`。使用 UTF-8 读取，核对 `version` 为 `0.6.0`，`started` 与 `finished` 符合本次运行时间，`mode` 对应 `setup` 或 `check`。要求进程退出码和 `code` 都为 0，`ok`、`files`、`desktop`、`probe.ok`、`probe.project` 均为 true，且 `probe.parts`、`probe.copies`、`probe.plates` 依次为 2、3、1。配置模式还应核对 `launch` 是 `opened` 或 `already-running`。
6. 若 shortcut 为 kept-other，原有快捷方式指向另一版，仍由用户决定是否更换。报告中的 swRegistered 只表示检测到 SOLIDWORKS 接口，bambuFound 仅表示找到切片程序，不代表验证过许可或上机功能。最后用简短中文告知目录、检查结果和待处理项。

## 退出码

| 代码 | 处理 |
|---|---|
| 0 | 自测通过。核对报告中的模式与启动状态。 |
| 10 / 12 | 运行库未就绪或需重启。请用户确认向导或本人重启后再试。 |
| 11 | 系统或程序文件异常。核对版本，重新完整解压。 |
| 20 / 21 | 试用示例或 WebView2 首页未通过，请检查本次报告的 `message`、`probe.stage` 和 `probe.error`。 |
| 30 | 主窗口启动未确认。若已有旧版在运行，提醒用户先保存工作。 |
| 40 / 41 / 64 | 报告不可写、已有配置助手运行、参数错误。不要沿用旧报告。 |

## 适用范围

基础自测使用独立示例检查孔位识别、自动选面镂空、排盘、防炒面分析和可编辑 3MF。便携版带有 Python、Shapely 和 manifold3d 等依赖，无需为它另装 Python 包。若报告提示缺少这些模块，请核对下载版本及解压完整性。自测不调用打印设备，也不验证圆角孔改径、手动拖动、真实装配转换或实机切片。

### 演示打印安全流程

如需演示，可下载同版 [PBS_R27_safety_demo.zip](https://github.com/lift-897/PBS-R27/releases/download/v0.6.0-beta.1/PBS_R27_safety_demo.zip)，按第 2 步核对 ZIP 校验值。仅操作新建的试件任务。

1. 导入试件，勾选封闭内腔、细高柱和大悬垂，点「一键分析」。在「交互 3D」的「打印安全」标签点选彩色区域，检查提示与选中的模型是否一致。
2. 点「自动排盘」。新防炒面建议应逐项关闭。选择「不更改，继续」或「沿用原参数，继续」，查看「整盘安全检查」。
3. 打开「导出可编辑工程」查看来源、模板差异、风险与内腔剖面。保持腔顶屏蔽选项关闭，演示到此即可。报告本机检测结果和界面限制，**不得替操作者勾选实机确认项**。不要以修改校验代码、参数文件或系统防护的方式绕过限制。

真实使用时由操作者在机旁核对设备、材料、打印板和工艺。临时切片后还要复核挤出路径，确认导出才保存上机文件。软件无法检查实际装料、首层粘附力或全部碰撞。自测通过仅说明基础流程可用。

### 其他功能与依赖

若电脑主人还希望试用新功能，可从同版发布页下载并核对 [PBS_R27_face_demo.zip](https://github.com/lift-897/PBS-R27/releases/download/v0.6.0-beta.1/PBS_R27_face_demo.zip)。新建试件任务，在侧板的「孔洞检查」里试选圆角保留方式，再用阶梯支架练习「一键镂空」和「移动镂空」。圆管 STL 用于演示曲面选取和投影，无法自动改孔径。几何校验不评估实际承载能力。请勿用旧版编辑新版加工记录。

日常使用时，可在第一排工具栏选择兼容耗材，第二排「重量预估」可以估算成品重量。含支撑的耗材估算需在排盘后调用本机 Bambu Studio 临时切片。多实体可合并处理或拆分分析。

本项目目前服务于战队研发，仍在测试完善。原生装配和零件转换需要可用的授权版 SOLIDWORKS。已切片导出和切片复核需要另装可信的 Bambu Studio。助手不会自动安装或激活这两款软件。请使用下方厂商官方渠道，切片程序路径由电脑主人核对。

- 上机文件仅支持 H2D、H2S 的 0.4 mm 标准流量喷嘴，按层打印，单盘单料、单喷嘴。机型和耗材预设按已核对的 Bambu Studio 02.09.01.70 配置内容比对。程序文件签名、实机和装料情况需另外核实。
- 可信模板缺少可验证的本机预设时，可能只允许导出可编辑 `.3mf`。其他机型也请先导出可编辑工程，在 Bambu Studio 切换实际机型、喷嘴、打印板和耗材，重新排盘切片并复核。
- 受保护机控指令或耗材等校验失败时，按提示还原可信模板或重选耗材。已排好的任务可用「仅导出 STL」保留几何，文件没有盘上位置、工艺和机器指令。

[微软 VC++ x64](https://learn.microsoft.com/zh-cn/cpp/windows/latest-supported-vc-redist?view=msvc-170) · [.NET Framework 4.8](https://dotnet.microsoft.com/zh-cn/download/dotnet-framework/net48) · [WebView2](https://developer.microsoft.com/zh-cn/microsoft-edge/webview2/#download) · [Bambu Studio](https://bambulab.cn/zh-cn/download/studio) · [SOLIDWORKS](https://www.solidworks.com/zh-hans/support/downloads)
