# 参与贡献

## 开始前

- 使用 Python 3.12 和 Git。安装 Node.js 可以运行前端回归及语法检查。
- 不要提交 `config.local.json`、`runs/`、模型答卷、查询缓存、凭据或本机路径。
- 不要在测试中调用真实模型或向外部服务发送项目内容。
- 代码、测试和文档使用简体中文说明面向用户的行为，内部名称保持英文即可。

## 本地检查

在项目根目录运行：

```powershell
python -B -m unittest discover -s tests -v
python -B -m compileall -q optiscout
node --check optiscout/static/app.js
```

需要冒烟时使用固定 fake 配置：

```powershell
python -B -m optiscout run tests/fixtures/sample_project `
  --config tests/fixtures/fake.json --offline --run-dir runs/sample
```

## 提交要求

- 每个行为修复都应带回归测试。
- 修改安全边界、审批、工作树或脱敏逻辑时，需要补充失败路径测试。
- 提交前运行 `git diff --check`，并确认工作区没有本地记录和配置。
- 不要把真实项目源码、密钥或模型响应放进 issue、Pull Request 或测试夹具。
