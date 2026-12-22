# BongoCat 小助手 v1.1.9

日期：2026-10-26。

帮队友开箱时，对方当前没有可送的宝箱就静默等待，避免反复提示“界面还没准备好”而让人误以为功能失效。

## 使用

退出旧版助手，等待退出完成，再运行 `dist/v1.1.9/bongo-gui-v1.1.9.exe`。游戏可以保持运行。命令行版为 `dist/v1.1.9/bongo-auto-v1.1.9.exe`。

## 调整

- 送箱检查发现目标箱位当前不可用、未执行赠送时，静默跳过并保留原有重试间隔。
- 选中的队友没有箱位、箱子已开过、候选箱位暂不可用或正在等待重试时，不再输出等待或重试日志。
- 宝箱恢复可用后自动继续，不需要重新开启功能或重新选择队友。
- 成功送出、Pets 不足、价格读取失败、赠送异常、请求超时及执行后未扣费的日志继续保留。
- 赠送未执行时不增加成功次数，即使同时发生其他消费也不会误计数。

## 验证

- 已在当前 Python 3.12 环境安装缺失的 pytest 9.1.1 及其依赖。
- `python -B -X utf8 -m unittest discover -s tools -p 'test_*.py'`：246 项全部通过，无跳过。
- `python -B -X utf8 -m pytest -q`：246 项测试、332 项子测试全部通过。
- 回归覆盖无箱位、箱位已开过、只有未选中队友的箱位、多轮等待、候选被拒后的退避重试，以及恢复可用后继续送出。
- 回归确认执行时箱位不可用不输出日志、不误计成功，后续重试成功仍输出成功日志；真实赠送异常和未扣费仍有提示。
- `python -B -X utf8 build/v1.1.9/verify_package.py`：GUI 和 CLI 的打包代码与当前源码一致，PE 版本为 1.1.9.0，GUI 的 Tcl/Tk 依赖齐全，CLI 的 `--version` 和 `--help` 实跑通过。
- 隐藏 Tk 窗口初始化及版本标题检查通过，worker 启动被禁止，没有连接游戏。结果为 `build/v1.1.9/smoke.json`。

## 构建

```powershell
$env:TCL_LIBRARY = 'build/v1.1.9/tk-runtime/tcl8.6'
$env:TK_LIBRARY = 'build/v1.1.9/tk-runtime/tk8.6'
python -B -X utf8 build_exe.py all
```

构建日志：`build/v1.1.9/build.log`。产物校验值：`dist/v1.1.9/SHA256SUMS.txt`。
