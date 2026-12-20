# PBS R27 · SOLIDWORKS 装配体批量导出 3MF 与拓竹自动排盘

**从 SOLIDWORKS Pack and Go 到 Bambu Studio，一次整理整套装配体的 3D 打印件。** PBS R27 目前主要适配战队的机械研发流程，0.4.0 beta.1 仍在测试和完善。

**Print Bridge for SOLIDWORKS** is a Windows app for batch 3D print preparation. Import a Pack and Go ZIP, STEP or STL files, review part quantities and holes, nest parts on build plates and export editable 3MF projects. Pre-sliced output currently supports Bambu Lab H2D and H2S only.

机械同学画完装配体后，往往还要逐个打开零件、找出哪些需要打印、统计重复件，再一个个导进切片软件。PBS R27 可以直接读 SOLIDWORKS Pack and Go 压缩包，把这些工作集中到一张可核对的清单里。确认零件、孔径和朝向后，就能按盘导出。

[下载 Windows x64 便携包](https://github.com/lift-897/PBS-R27/releases/download/v0.4.0-beta.1/PBS_R27_Beta_x64.zip) · [给本机 AI 的安装单](https://github.com/lift-897/PBS-R27/releases/download/v0.4.0-beta.1/PBS_R27_AI_Setup.pdf) · [图文手册](docs/README.md) · [版本与校验值](https://github.com/lift-897/PBS-R27/releases/tag/v0.4.0-beta.1)

![H2D 自动排盘，两个小件置入开口环，四件共用一盘](docs/images/nesting04.png)

## 用一套试件看看能省多少空间

[下载开口环套排试件](https://github.com/lift-897/PBS-R27/releases/download/v0.4.0-beta.1/PBS_R27_nesting_demo.zip)，直接将 ZIP 拖进窗口。试件为公开生成的 STEP，无需 SOLIDWORKS。

1. 选择 **H2D 右喷嘴**，保留默认 20 mm 间距，点「自动排盘」。在本版测试中，两块小板放在直径 246 mm 的开口环内，长板留在外侧，四件只用一盘。在「模板与工艺」关闭套排再排一次，需要两盘。
2. 观察喷嘴旁的耗材选择框。默认沿用当前打印模板的第一种耗材，也可选择兼容预设。切换耗材后重新排盘。当前任务所有打印盘使用同一种耗材。
3. 点 **重量预估** 查看成品克数。排盘后点 **切片复核**，本机 Bambu Studio 会临时切片，分别估算成品净重、支撑和总耗材。下面的结果使用 PLA Basic，并对开口环和长板采用外侧 Brim。实际用量随工艺和耗材变化。

![成品净重与总耗材分列，展示每件重量及估算费用](docs/images/weight04.png)

## 零件检查与加工

- **一键镂空** 支持近等厚单实体 STEP 板件。可混排长槽、椭圆、圆、正六边形和三角形，自动推荐或手调留边、间隔、长径和圆角。先改孔，再预览确认。保留原始 CAD，承载、密封、配合和走线需自行复核。
- **防炒面** 与孔洞检查并列，排盘后按实际朝向和喷嘴复核。可仅对勾选款应用建议，或保留原参数。几何评级属于本项目估算，可参考[拓竹的炒面排查指南](https://wiki.bambulab.com/zh/filament-acc/filament/print-quality/spaghetti)核对实机条件。
- **多实体恢复** 可合为一件或拆分继续分析。分离组合保留间距。其他失败件可在「待手动」导出 STEP / STL 副本交给 Bambu Studio。

[下载镂空、多实体与细高件试件](https://github.com/lift-897/PBS-R27/releases/download/v0.4.0-beta.1/PBS_R27_tools_demo.zip) · [查看操作说明](src/guide.txt)。旧版不识别镂空记录，请使用新版处理新版任务。

![五种镂空图形混排与几何预览](docs/images/cutouts04.png)

## 哪些打印机可以直接导出

| 打印机 | 在 PBS R27 中选择 | 导出后要做的事 |
| --- | --- | --- |
| 拓竹 H2D | 选择左或右喷嘴，导出上机文件 | 核对已切片的 `.gcode.3mf` 与实际设备、喷嘴、耗材和打印板是否匹配 |
| 拓竹 H2S | 选择单喷嘴，导出上机文件 | 同样复核机型、耗材和切片预览 |
| 其他机型 | 导出可编辑工程 `.3mf` | **在 Bambu Studio 里改成实际机型、喷嘴、打印板和耗材，重新排盘、切片并检查结果** |

**目前仅 H2D、H2S 支持一键导出上机文件**，需要另装 Bambu Studio。PBS R27 只生成文件，不会向打印机发送任务。请勿把这两款机器的切片文件直接用于其他设备。其他机型能否使用取决于切片软件的适配情况。

## 第一次使用

1. 在 [本版发布页](https://github.com/lift-897/PBS-R27/releases/tag/v0.4.0-beta.1) 选择 `PBS_R27_Beta_x64.zip`。核对 `SHA256SUMS.txt` 后完整解压到本机可写的新文件夹。GitHub 自动生成的 Source code 压缩包只包含源码。
2. 打开 `PBS R27` 目录，双击 **`PBS-Setup.exe`**。助手会检查运行库、试跑示例、验证桌面窗口，并在成功后打开软件。以后直接用 `PBS R27.exe`。本内测版程序未做代码签名，请仅使用可信来源的文件，遵守本机的安全策略。
3. 在首页点「试用示例」，核对 **2 款、3 件**，点「自动排盘」应得到 **1 盘**。选择「导出可编辑工程」即可跑通基础流程，无需连接打印机。
4. 换成自己的可信项目 ZIP。若包含原生装配，先点「读取总装」并选择顶层装配。检查数量、材料和待确认项，再点「一键分析」。

也可以让有本机文件和程序操作权限的 AI 参照 [AI 安装说明](AI-SETUP.md) 或发布页的安装单代办。普通聊天 AI 只能提供指导。许可、系统授权和重启由电脑主人确认。

## 从清单到整盘

- **筛选零件**　参考文件名、材料属性、装配实例和清单，标出推荐、待确认和排除项。设计材料只用于判断用途，实际打印耗材仍按模板核对。
- **检查孔位**　切换图片和交互 3D，点选孔位复核。可以保留原孔、按建议补偿或手动指定目标直径。先分清通孔、攻丝底孔和嵌件孔，再决定改不改。STL 只校验网格，不自动改孔。
- **设定打印参数**　按款调整数量、填充和支撑，默认采用推荐面朝下。排盘后可按件重新选面，修改后重新排盘。沿用模板中未调整的设置。
- **处理例外**　分析失败时可重试，或选「忽略失败并继续」。跳过的款留在「待手动」，导出前请对照装配清单补齐。

套排只考虑全高度投影中可用的空位，保留设定间距。请在切片预览中检查支撑、Brim 和首层，尤其是带凹槽或悬垂的零件。

## 环境与限制

| 场景 | 所需环境 |
| --- | --- |
| 试用示例、STEP / STP / STL、可编辑工程 | Windows 10 / 11 x64，.NET Framework 4.8、WebView2 和 VC++ v14 x64。便携版带 Python 和几何库 |
| 原生 SLDPRT 转换、SLDASM 装配实例 | 本机另装有授权且能打开对应版本图纸的 SOLIDWORKS，包内要有完整引用 |
| 导出已切片文件 | 本机另装 Bambu Studio，在「设置」中核对程序路径及打印模板 |

本工具按任务在本机处理文件。只打开来源可信的图纸。大装配、缺少引用、镜像、虚拟件、装配级加工或特殊孔型都可能需要人工处理。**每次打印前请复核漏件、尺寸、支撑与切片预览。**

## 文档与反馈

- [图文手册 PDF](docs/README.pdf) · [离线 HTML 源文件](docs/README.html) · [双孔侧板练习件](docs/练习件_双孔侧板.zip) · [从源码构建](BUILD.md)
- [提交问题](https://github.com/lift-897/PBS-R27/issues) 时，请说明 PBS 与 Windows 版本、输入格式、复现步骤，以及内置示例是否正常。截图和日志先遮住用户名与路径，请勿上传战队内部图纸、原始装配体或授权信息。

## 许可

PBS R27 原创代码以 [GPL-3.0-only](LICENSE) 发布。第三方组件、打印配置及标识说明见 [NOTICE.md](NOTICE.md)。这是战队独立开发的工具，与 SOLIDWORKS 和 Bambu Lab 无官方从属关系。
