# 许可与第三方组件

PBS R27 是战队为机械研发工作流开发的独立工具。项目与 Dassault Systèmes、SOLIDWORKS 或 Bambu Lab 没有官方从属关系。产品名、商标及队标仍归各自权利人所有。本项目未授予代表战队或厂商发布产品的权利。

## 原创部分

Copyright (C) 2026 PBS R27 contributors

除单独标明的第三方内容外，PBS R27 的原创程序源码、构建脚本和配置助手以 **GNU General Public License version 3 only** 发布（`GPL-3.0-only`），完整条款见 [LICENSE](LICENSE)。程序按现状提供，不附带适销性或特定用途适用性保证。修改和再分发请按许可证保留声明并提供相应源码。

## 外部内容

- [Three.js](https://github.com/mrdoob/three.js/tree/r146) 和 OrbitControls 使用 MIT 许可，许可文本见 [LICENSES/Three.js.txt](LICENSES/Three.js.txt) 及源码中的 `src/ui/three.txt`。
- H2D、H2S 的 JSON 是从战队使用的 Bambu Studio 02.09.01.70 工程提取的打印配置。含厂商提供的配置、启动和结束指令等内容。上游 [Bambu Studio](https://github.com/bambulab/BambuStudio) 和 [BBL 配置](https://github.com/bambulab/BambuStudio/tree/master/resources/profiles/BBL) 的权利与适用许可由上游保留，随附 [上游 AGPL-3.0 许可文本](LICENSES/AGPL-3.0.txt)。这些配置不代表设备厂商对 PBS R27 的认证。
- 0.7 版的机型范围和工程配置索引以 Bambu Studio [02.09.01.70](https://github.com/bambulab/BambuStudio/tree/v02.09.01.70/resources/profiles/BBL) 和 [02.09.02.65](https://github.com/bambulab/BambuStudio/tree/v02.09.02.65/resources/profiles/BBL) 的 BBL 预设及 Studio 回读结果为依据。逐机型来源和取值说明见 [machines.json](src/machines.json)。[配置索引](src/preset_index.json) 中的上游配置内容沿用上游许可。新组合要求本机安装匹配的 Studio 预设，采用默认工艺、打印板和耗材，仅生成可编辑工程或几何文件。
- 预切片导出仍仅限 H2D、H2S 0.4 mm 标准流量组合，以战队参考工程及已核对的 Bambu Studio 02.09.01.70 系统预设为比对依据。界面「官方」标注用于已核对的厂商预设项。软件检查配置内容，不能验证切片程序本身、实机、打印板或实际耗材。请从[拓竹官网](https://bambulab.cn/zh-cn/download/studio)获取 Bambu Studio。
- 随包 Skill、命令行和 MCP 本地服务的原创代码采用与本项目相同的 GPL-3.0-only 许可。第三方 AI 客户端和模型服务需另行配置。目录授权只限制 PBS 的 MCP 工具。返回的任务摘要、文件名、路径和查询结果由所选客户端按其规则处理。
- 防炒面检查参考[拓竹 Wiki 的炒面排查指南](https://wiki.bambulab.com/zh/filament-acc/filament/print-quality/spaghetti)。风险分级、非首层降速上限、路径净距提醒和兼容补值由 PBS R27 制定，不属于厂商认证的安全阈值。
- Windows 便携版由源码构建并附带 [Microsoft.Web.WebView2 SDK](https://www.nuget.org/packages/Microsoft.Web.WebView2/1.0.3537.50) 的分发组件，许可和第三方声明位于便携包的 `WebView2-LICENSE.txt`、`WebView2-NOTICE.txt`。WebView2 Runtime 和系统运行库由用户通过微软官方安装程序安装。
- 便携版随附 CPython 和 CAD、网格处理等 Python 包。Python 许可见 `runtime/LICENSE.txt`，依赖的元数据与许可在 `runtime/Lib/site-packages`。依赖可按 [requirements.txt](requirements.txt) 和 [构建说明](BUILD.md) 获取。外部组件仍沿用各自许可。
- 选面镂空和切片路径检查使用 [Shapely 2.1.2](https://github.com/shapely/shapely) 处理投影轮廓与间距。Windows 发行包内的 `shapely-2.1.2.dist-info/licenses/` 提供 BSD 3-Clause 许可文本、[GEOS](https://libgeos.org/) 的 LGPL 2.1 许可文本和 Windows 运行库声明，分别见 `LICENSE.txt`、`LICENSE_GEOS`、`LICENSE_win32`。
- [Manifold](https://github.com/elalish/manifold) 的 Python 包 `manifold3d 4.0.0` 用于网格布尔运算和实体检查。Apache License 2.0 许可文本及作者名单见 `manifold3d-4.0.0.dist-info/licenses/LICENSE` 和 `AUTHORS`。上述两个 `.dist-info` 目录均位于便携版 `runtime/Lib/site-packages/` 下。
- 手册中的 Windows 和微软网页截图用于说明安装步骤。SOLIDWORKS 和 Bambu Studio 桌面应用不随本程序提供，使用者需分别安装并满足相应授权要求。

发现误标的第三方内容时，请通过仓库的 Issues 提供文件位置及上游来源，不要附带私人装配体。
