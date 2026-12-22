# PBS R27 下载核验

**先核验，后解压。** 固定项目为 [lift-897/PBS-R27](https://github.com/lift-897/PBS-R27)，本版标签为 [v0.7.4-beta.1](https://github.com/lift-897/PBS-R27/releases/tag/v0.7.4-beta.1)。本版没有 Windows 发布者签名。GitHub 的不可变发布和发布证明可以核实文件是否属于指定发布，无法证明代码没有缺陷或账号在发布之前可信。

## 给本机 AI 的请求

> 只检查 PBS R27 v0.7.4-beta.1 下载包，先不解压、不启动。核对仓库和标签、GitHub Immutable 标记、对应安装包的发布证明与 SHA-256。优先比对我从战队独立拿到的指纹。若不一致或不可验证，立即停止并报告具体差异，不能用下载页的值替换独立指纹。告诉我验证了什么、还缺什么。

从可信渠道取得这段说明。若怀疑整个仓库被改，请在已经信任的 PowerShell 或 GitHub CLI 中检查，不要先运行下载包内或陌生分支的脚本。

## 两条核验途径

1. 使用受信任且支持此命令的 GitHub CLI。在 ZIP 所在目录执行以下命令。先核对仓库和标签。此命令验证 [GitHub 发布证明](https://docs.github.com/en/repositories/releasing-projects-on-github/verifying-the-integrity-of-a-release)，不运行 ZIP。

```powershell
gh release verify-asset v0.7.4-beta.1 .\PBS_R27_Beta_x64.zip --repo lift-897/PBS-R27
```

2. Windows 内置命令也可算出文件摘要，优先和战队通过独立渠道发送的 64 位指纹逐字对照。下载页的 `SHA256SUMS.txt` 可用于二次核对。

```powershell
(Get-FileHash -LiteralPath .\PBS_R27_Beta_x64.zip -Algorithm SHA256).Hash
```

从已核实的仓库版本运行下面的命令可自动核对固定版本、GitHub 锁定状态、附件摘要及本地文件，不解压、不执行软件。另有独立指纹时追加 `-ExpectedSHA256` 和实际指纹。安装流程还会检查发布页清单。

```powershell
& .\setup\Connect-PBS.ps1 -VerifyArchive 'D:\Downloads\PBS_R27_Beta_x64.zip'
```

- **摘要不符、来源或版本不符、缺少锁定**。停止安装，记录仓库、标签和两个摘要。不要双击程序、取消系统防护或把陌生证书导入信任库。
- **网络失败或 API 限流**。当前无法完成在线核验。稍后重试。此现象本身不能证明发生了攻击。
- **已解压的旧目录**。ZIP 摘要不能说明该目录未被改动。怀疑异常时请保留原始图纸和独立备份，在新目录解压已核验的软件。不要把旧的 EXE、运行库或脚本复制过去。0.7.0 及更早的公开版本未补锁。
- **升级**。保存并关闭旧程序。保留整个工作区及共享归档库。不要通过回退旧版获取本版停用的上机功能。

## 软件内和 AI 的更新提示

从 0.7.3 开始，启动界面、AI 无参数机型查询和任务预检默认检查更新。检查成功后缓存 6 小时。可点版本按钮或在设置中关闭、手动刷新。给无人值守的进程设置环境变量 `PBS_NO_UPDATE_CHECK=1` 可完全停用这一通道，`PBS_NO_STUDIO_OPEN=1` 可禁止自动打开切片软件。更新请求只访问固定 GitHub 仓库和 GitHub 的附件托管服务，不上传模型、任务、目录或凭据。网络服务会看到常规连接信息。

1. 核对主分支 `release-lock.json`、版本号、已发布且锁定的标签，以及 Windows 附件的 SHA-256。只展示锁定标签中 `update-notes.json` 的纯文本条目，并比对清单中的指纹。发布网页标题与说明可修改，不用作软件的更新指令。
2. 先核对版本、改动和摘要，再选择是否准备新版。此同意与排盘授权分开。下载前重新检查锁定状态和指定版本，核对 `SHA256SUMS.txt` 自身及其记录的压缩包摘要、实际下载长度与文件摘要。若不符则停止。缓存只供提示，不能用它批准安装。
3. 通过后仅解压到新的 `%LOCALAPPDATA%\Programs\PBS-R27\<版本>\PBS R27`。原文件、模型和 AI 配置保留。保存任务、关闭旧版，在新目录核对文件后自行运行 `PBS-Setup.exe`。如原桌面入口已存在，使用带版本号的独立入口。外置 Skill、CLI 绑定与 MCP 客户端按需改指新目录。
4. 提示来自启动检查，关闭时不会后台常驻。断网可继续本机任务。校验只覆盖下载和准备时刻，不保证解压后文件一直可信。固定清单与附件都在 GitHub，无法单靠它们排除发布账号或构建机已经失陷。敏感环境请另外通过可信渠道核对独立指纹及 GitHub 发布证明。

## 维护者巡检

[GitHub Actions](https://github.com/lift-897/PBS-R27/actions/workflows/release-integrity.yml) 每天计划执行一次，也可手动运行。它检查主程序、独立 Skill、手册、机型表和摘要清单的发布证明并核对文件摘要，不运行安装包，不接触用户电脑、图纸或 AI 密钥。固定版本不再是最新发布、发布锁异常、文件摘要或证明无法核实都会令检查失败。请检查日志并在 GitHub 通知设置中启用 Actions 失败通知。检查并不保证实时送达，定时任务可能延迟，公开仓库长期无活动时可能被暂停。

保留独立渠道的版本号与 SHA-256，例如战队单独管理的发布台账。若账号、构建机或工作流本身失陷，单一仓库内的指纹和绿色状态不能建立独立信任。不要把完整图纸、令牌或用户目录上传至问题区。

参考 [GitHub 不可变发布机制](https://docs.github.com/en/code-security/concepts/supply-chain-security/immutable-releases) 和 [定时任务限制](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)。
