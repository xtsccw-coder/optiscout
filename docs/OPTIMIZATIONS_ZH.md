# 巡逻和历史面板优化说明

[返回首页](../README.md) · [使用手册](usage.md) · [变更记录](../CHANGELOG.md)

以下改动在开发分支上，尚未发布新版安装包。

## 依赖升级不再漏报

例如，项目把 `tenacity~=8.0` 改为 `tenacity~=9.0`。以前程序会把 `~` 当成包名的一部分，虽然看到了版本变化，却找不到对应的建议。修复后，离线样例只复核相关的 C03 一次；没有新变化时再巡逻，模拟模型调用为零。

- Python 包按 [PyPA 包名规范](https://packaging.python.org/en/latest/specifications/name-normalization/) 比对。`Friendly.Bard`、`friendly_bard` 和 `friendly--bard` 指向同一个包。报告仍展示用户写下的原始声明。
- `~=` 属于[版本限制](https://packaging.python.org/en/latest/specifications/dependency-specifiers/)。Python 的规则不套到 npm 包名或 Go 模块路径上。多个版本无法可靠配对时，不猜哪条是升级。
- 一次巡逻内，多条建议引用同一源文件时，复用“有没有提到这个包”的判断，不反复解压全文。下次巡逻重新判断。测试中，10 条建议共用一份原文约 440 KB 的源码快照，解压从 10 次降至 1 次。

## 历史面板不会擅自切到其他项目

查看记录时，如果文件被移动或暂时读不到，面板会撤下旧操作并保留原记录编号。文件恢复后会重新打开原记录，也可以手动选择其他项目。重新写入同样大小的状态文件、方案数量改变、报告恢复可读、同一模式的巡逻更新，都能触发相应刷新。

摘要列表只检查它实际展示的内容，不为每条历史记录遍历执行日志。打开详情仍会检查对应的文件、试改记录和方案目标。审批与写入前的检查没有省略。

## 实测与复查

Windows x64、Python 3.12.10，使用 500 条临时记录，通过本机 HTTP 预热后重复 9 次，取中位数。两个版本使用同一份 [测速脚本](../tools/benchmark_panel.py)。

| 场景 | 基线 `6054d5d` | 优化后 `3fc6648` |
| --- | ---: | ---: |
| 历史列表刷新 | 94.69 ms | 29.12 ms |
| 已打开记录的详情刷新 | 15.60 ms | 3.56 ms |
| 列表未变时的响应正文 | 249,056 字节 | 19 字节 |

首次加载和列表变化时仍传完整数据。字节数不含 HTTP 头，随目录名长度和样例内容变化。以上数字不包括模型执行和项目测试时间。

```powershell
python -B -X utf8 tools/benchmark_panel.py --records 500 --rounds 9
python -B -X utf8 -m unittest discover -s tests -p test_panel_history.py
python -B -X utf8 -m unittest discover -s tests -p test_patrol.py
```

在旧版复测时，把同一脚本放到旧版的 `tools` 目录。测试使用临时目录和离线样例，不会改动真实项目，也不调用付费模型。
