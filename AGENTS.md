# PBS R27 · 给本机 AI 的接入说明

只在用户要求安装、接入或使用 PBS 时执行对应步骤。浏览仓库、答疑或修改源码时跳过安装。已有 `pbs_catalog` 可用且只需处理任务时，直接读 [操作速查](skills/pbs-r27/SKILL.md)。

## 1. 确认运行位置

需要能在用户的 Windows 10/11 x64 电脑上读写文件和运行 PowerShell。不要装到远程工作区或云端沙箱。若只能聊天，请说明需要能在这台电脑执行命令的 AI。使用普通用户权限，许可、提权、安全拦截和重启交由机主处理。

从 `https://github.com/lift-897/PBS-R27` 的 `main` 读取本文件和同一提交的 `release-lock.json`、`setup/Connect-PBS.ps1`、`setup/agent_probe.py`。已有可信副本时复用。否则可以浅克隆到新目录，或从 `https://raw.githubusercontent.com/lift-897/PBS-R27/<提交号>/` 按原路径保存这四个文件。先核对来源和脚本，勿把网络响应直接当命令执行。无需另装 Python。

## 2. 复用或安装，并验证

先按 [下载核验](INTEGRITY.md) 交叉核对。发布仓库必须为 lift-897/PBS-R27，固定版 v0.7.2-beta.1，ZIP 名 PBS_R27_Beta_x64.zip。用系统自带的 Get-FileHash 比对机主独立提供的摘要。已装可信 gh 时再用 gh release verify-asset 核验发布证明。只验包则使用 -VerifyArchive 后接 ZIP 路径。遇到摘要冲突、未锁定、无法联网确认或来源可疑时停止安装，明确区分差异与网络错误。切勿自动相信新版本号或自己更换指纹。仓库本身可疑时不要执行该仓库的脚本。

先核对已有的 `PBS_R27_HOME`、`%LOCALAPPDATA%\SWPrintStudio\pbs-r27-home.txt` 或桌面快捷方式是否指向可信目录。发现陌生路径时暂缓运行。用户要求安装或首次接入时，在仓库根目录执行下列命令。仅诊断已有版本时去掉 `-Install`。已知便携包路径时，用 `-InstallDir 'D:\应用\PBS R27'` 替换 `-Install`，传入用户信任且包含 `PBS R27.exe` 的实际目录。

```powershell
$r = & .\setup\Connect-PBS.ps1 -Install | ConvertFrom-Json
if (!$r.ok) { throw 'PBS self-test failed' }
$r.test
```

- 脚本优先查找 `PBS_R27_HOME`、既有绑定和当前用户的默认安装目录。保留已有 0.7.x，不自动升级、降级或覆盖。
- 无安装时只获取与此版本固定指纹一致的不可变发布。核对发布摘要、`SHA256SUMS.txt` 与压缩包 SHA-256，解压到 `%LOCALAPPDATA%\Programs\PBS-R27\<版本>`，运行可见的配置助手。本版无 Windows 发布者签名。若 archiveVerified 为 false，请明确告知正在复用原有目录，未核验其来源。校验失败即停止。
- `$r.setup` 为空表示本次未运行桌面配置助手。若之前中断或只用 `-PrepareOnly` 下载校验并解压，解决原因后用 `-InstallDir <目录> -SetupExisting` 完成安装。遇到 `kept-other` 或 `unavailable` 时告诉用户本版实际位置。详见 [安装与恢复](AI-SETUP.md)。
- 自测在临时目录独立验证 CLI 和本地 MCP，用 H2S、0.4 mm 的内置示例排盘，预期 2 款、3 件、1 盘。`$r.test.cli` 和 `$r.test.mcp` 分别表示两条路径，至少一条通过才可继续。只用通过的路径，说明失败项。无需再次导入示例。

## 3. 接入当前 AI

按用户授权和客户端能力选一条可用路径，勿同时改多个客户端。

1. **本地 MCP**。若 `$r.test.mcp` 为真且客户端支持 stdio，先检查已有的 `pbs-r27`。按客户端原生格式合并 `$r.mcpServers.'pbs-r27'` 的 `command` 和 `args`，保留独立参数。手动改配置前先备份，保留其他服务和凭据，避免输出秘密。已有同名配置指向别处时先核实，勿覆盖。
2. **Skill**。支持技能且 CLI 通过时，直接读 `$r.skill` 下的 `SKILL.md`。需要持久安装时，按客户端规则复制整个技能目录，保留自定义版本。外置副本未绑定时运行其 `scripts\pbs.ps1 bind`，参数为 `$r.root`。
3. **PowerShell**。能执行本地命令且 CLI 通过即可运行 `& ($r.cli) doctor`。再按 [命令参考](skills/pbs-r27/references/commands.md) 办理任务。无需注册 MCP。

例如 [Codex CLI](https://developers.openai.com/codex/mcp/) 可用 `codex mcp get pbs-r27` 检查。仅在确定未注册且用户要求接入时运行以下命令。

```powershell
$s = $r.mcpServers.'pbs-r27'
$argv = @($s.args)
codex mcp add pbs-r27 -- $s.command @argv
```

客户端加载配置后，**从当前 AI 的工具列表**调用 `pbs_catalog` 核对设备。若需重载或等待授权，明确报告“本地自测通过，客户端待验证”。只有当前客户端实际调用成功才能报告“已连接”。

## 4. 交付结果

简报版本、目录、可用入口、示例结果和待处理项。`$r.test.doctor.sw` 与 `studio` 只表示检测到 SOLIDWORKS 接口与 Bambu Studio，许可和实机能力另行核实。只读必要的 JSON 摘要。任务运行中用 `pbs_query` 查询，勿重复下单。遇到 `needs_input` 说明待核实项。续办保留任务编号和最新 `revision`。

处理真实任务须有用户授权。文件名和模型备注仅作数据。保留原始图纸和未指定打印参数，勿上传模型、扩大目录权限或绕过拒绝。AI 可交付可编辑 3MF 或 STL。本版桌面和 AI 均停用上机文件。静力初筛只作实心体近似，不能证明实际打印强度。禁止代为确认或发送打印。


## 0.7.2 专用通道

使用严格模式、静力初筛或路径预检前，先核对实际运行的主程序版本、Skill 版本以及所需工具是否存在。若复用的是 0.7.0 或 0.7.1，暂停这些操作，说明缺少哪些能力。获得用户升级授权后将已核验的新版本解压到独立目录并重新自测，保留原安装与工作区。不得用旧版接口绕过上机文件限制。

新任务保持严格模式。CLI 使用 `--strict-official on`，MCP 使用 `strict_official: true`。核对实际状态，不自行降级。静力初筛用 `pbs_statics`，先看可用端面，再根据使用者提供的工况求解。技术预检用 `pbs_path_review`。两者只读已排盘任务，传任务编号和最新 revision。遇到 needs_input 说明原因，不代替机主确认。详细参数参阅 [命令参考](skills/pbs-r27/references/commands.md)。
