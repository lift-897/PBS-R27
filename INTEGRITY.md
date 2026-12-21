# PBS R27 下载核验

**先核验，后解压。** 固定项目为 [lift-897/PBS-R27](https://github.com/lift-897/PBS-R27)，本版标签为 [v0.7.2-beta.1](https://github.com/lift-897/PBS-R27/releases/tag/v0.7.2-beta.1)。本版没有 Windows 发布者签名。GitHub 的不可变发布和发布证明可以核实文件是否属于指定发布，无法证明代码没有缺陷或账号在发布之前可信。

## 给本机 AI 的请求

> 只检查 PBS R27 v0.7.2-beta.1 下载包，先不解压、不启动。核对仓库和标签、GitHub Immutable 标记、对应安装包的发布证明与 SHA-256。优先比对我从战队独立拿到的指纹。若不一致或不可验证，立即停止并报告具体差异，不能用下载页的值替换独立指纹。告诉我验证了什么、还缺什么。

从可信渠道取得这段说明。若怀疑整个仓库被改，请在已经信任的 PowerShell 或 GitHub CLI 中检查，不要先运行下载包内或陌生分支的脚本。

## 两条核验途径

1. 使用受信任且支持此命令的 GitHub CLI。在 ZIP 所在目录执行以下命令。先核对仓库和标签。此命令验证 [GitHub 发布证明](https://docs.github.com/en/repositories/releasing-projects-on-github/verifying-the-integrity-of-a-release)，不运行 ZIP。

```powershell
gh release verify-asset v0.7.2-beta.1 .\PBS_R27_Beta_x64.zip --repo lift-897/PBS-R27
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

## 维护者巡检

[GitHub Actions](https://github.com/lift-897/PBS-R27/actions/workflows/release-integrity.yml) 每天计划执行一次，也可手动运行。它检查主程序、独立 Skill、手册、机型表和摘要清单的发布证明并核对文件摘要，不运行安装包，不接触用户电脑、图纸或 AI 密钥。固定版本不再是最新发布、发布锁异常、文件摘要或证明无法核实都会令检查失败。请检查日志并在 GitHub 通知设置中启用 Actions 失败通知。检查并不保证实时送达，定时任务可能延迟，公开仓库长期无活动时可能被暂停。

保留独立渠道的版本号与 SHA-256，例如战队单独管理的发布台账。若账号、构建机或工作流本身失陷，单一仓库内的指纹和绿色状态不能建立独立信任。不要把完整图纸、令牌或用户目录上传至问题区。

参考 [GitHub 不可变发布机制](https://docs.github.com/en/code-security/concepts/supply-chain-security/immutable-releases) 和 [定时任务限制](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)。
