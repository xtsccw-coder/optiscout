![optiscout · 给代码拍张热成像，越热的地方越值得改](assets/banner.svg)

<div align="center">

[![最新版本](https://img.shields.io/github/v/release/xtsccw-coder/optiscout?label=%E6%9C%80%E6%96%B0%E7%89%88%E6%9C%AC&color=FF8A3D)](https://github.com/xtsccw-coder/optiscout/releases/latest)
![Windows 10 / 11](https://img.shields.io/badge/Windows-10%20%2F%2011-D42A72)
[![MIT 许可证](https://img.shields.io/badge/%E8%AE%B8%E5%8F%AF%E8%AF%81-MIT-7C2F8C)](LICENSE)

**[下载安装版](https://github.com/xtsccw-coder/optiscout/releases/latest/download/optiscout-setup-x64.msi)** · [免安装版](https://github.com/xtsccw-coder/optiscout/releases/latest/download/optiscout-windows-x64.zip) · [使用手册](docs/usage.md) · [更新记录](CHANGELOG.md)

</div>

# optiscout

**给它一个代码项目，它会告诉你哪里值得改、有没有现成的库可以直接用，每条建议都附上依据。**

看中哪条，可以让 AI 在一份独立副本里试着改，你满意了再写进项目。

![optiscout 的建议页。上方是代码热场，下方写明问题、预期收益、代价和风险](assets/panel.png)

<div align="center"><sub>图中是自带的示例项目，数据是模拟的，路径做了简化。这是浏览器里的只读页面，桌面版还能直接点按钮试改。</sub></div>

## 三步上手

1. 下载[安装版](https://github.com/xtsccw-coder/optiscout/releases/latest/download/optiscout-setup-x64.msi)，装好后打开。不用另装 Python。
2. 点 **看示例报告**，先看看结果长什么样。不用账号。
3. 选好自己的项目文件夹，点 **开始检查**。可以用电脑上的 Codex CLI、Claude Code 或 Gemini CLI，也可以在「模型」里填 API 密钥。

看到想改的，点 **试改这条**，核对方案和改动，满意了再点 **写入项目**。只想看看项目概况，点 **只看本机概况** 就行，不联网，也不调用 AI。

> 程序还没有数字签名，Windows 可能提示“未知发布者”。如果窗口打不开，先装 [WebView2 运行时](https://developer.microsoft.com/microsoft-edge/webview2/)。

## 它能做什么

| 你想做的事 | 它怎么帮你 | 详细说明 |
| --- | --- | --- |
| 找出值得改的地方 | 扫描代码，对照标准库、现成的库和同类项目，写成中文报告 | [常用命令](docs/usage.md#常用命令) |
| 先试改再决定 | 在独立副本里修改，跑检查，再请 AI 复核 | [试改和采纳](docs/usage.md#让模型试改自己决定是否采纳) |
| 知道是不是真的快了 | 改动前后各测一遍，提升不明显就不留 | [怎么测速](docs/usage.md#怎么判断真的快了) |
| 过段时间再看看 | 比较代码和依赖的变化，只提醒值得看的 | [巡逻](docs/usage.md#巡逻和审批) |

## 开始之前，请留意

- **你点「写入项目」，改动才会进项目。** 工具不会替你推送到 GitHub。
- **真实分析会把代码片段发给你选的 AI 服务**，可能收费。涉密的项目请别交给云端服务。
- **只分析信得过的项目。** 批准试改，就等于允许计划里的命令在你的电脑上运行。
- **试改期间先别动原来的文件。** 工具发现原项目变了会停下来，但不会帮你恢复。
- **报告和运行记录里可能有你的源码**，别直接发给别人。

更多细节见[安全边界](docs/usage.md#安全边界)。

## 喜欢用命令行？

需要 Python 3.12，不用安装别的包。下面这条跑的是离线示例，不用账号：

```powershell
git clone https://github.com/xtsccw-coder/optiscout.git
cd optiscout
python -B -m optiscout run tests/fixtures/sample_project --config tests/fixtures/fake.json --offline --run-dir runs/sample
```

跑完打开 `runs/sample/report.md` 就能看到报告。分析自己的项目之前，先运行 `python -B -m optiscout doctor` 检查环境。

## 想了解更多

[v0.2.2 更新说明](https://github.com/xtsccw-coder/optiscout/releases/tag/v0.2.2) · [巡逻和历史面板优化说明与实测数据](docs/OPTIMIZATIONS_ZH.md)

[使用手册](docs/usage.md) · [设计说明](docs/design.md) · [路线图](docs/roadmap.md) · [参与贡献](CONTRIBUTING.md) · [报告安全问题](SECURITY.md)

代码按 [MIT 许可证](LICENSE)开源。
