# BongoCat 小助手 v1.1.14

日期：2026-10-26。

修复库存刷新被误识别为凭证补充的问题，包括反复记录“表情宝箱凭证补充 +90（0 → 90）”。

## 使用

退出旧助手后运行 `dist/v1.1.14/bongo-gui-v1.1.14.exe`。
命令行版为 `dist/v1.1.14/bongo-auto-v1.1.14.exe`。
重新连接后重新建立本次观测基线，不沿用旧会话中已经误记的补充时间或预测样本。

## 修复

- 读取凭证前后均检查 `CatInventory.FetchingItems`、`IsInitialized` 和实例是否一致。库存加载、重建或实例切换期间返回未知数量，暂停补充判定。
- 旧逻辑只拒绝完全空的库存字典；异步刷新时，字典可能已经恢复部分物品，但尚无凭证条目或只有空列表。这些状态曾被算成真实的 0，恢复原有库存后便误报为补充。
- 保留原有有效数量基线：短暂刷新后数量仍为 90，不记录新增；89 恢复为 90，只记录净增加 1。读取缺口超过五秒则沿用原规则重新建立基线，不推断缺口中的补充。
- 仍然识别真实库存中的消耗、耗尽及净增加，不按增加数量大小屏蔽事件。刷新恢复不会污染补充间隔样本。

## 自动换装与刷新

项目现有游戏代码中，`HatRandomizer.RandomizeCosmeticsRoutine` 按用户设置间隔调用换装，`CatCosmetics.EquipItem` 切换装扮并更新相关状态，未见直接发放凭证或调用全量库存刷新的操作。

全量库存刷新由 `CatInventory.Start` 的独立定时器每 120 秒触发。`Inventory.Client.GetAllItems` 清空缓存，异步结果逐项重建后才调用完成回调。因此换装时间与异常日志接近，不能据此认定换装发券；本次直接修复已复现的缓存恢复误判。

证据位置：

- `analysis/decompiled/Assembly-CSharp/BongoCat/HatRandomizer.cs`
- `analysis/decompiled/Assembly-CSharp/BongoCat/CatCosmetics.cs`
- `analysis/decompiled/Assembly-CSharp/BongoCat/CatInventory.cs`
- `analysis/cooldown-normal/Inventory.cs`

## 验证

- 完整 pytest：310 项测试、374 项子测试通过。
- 新增回归在修复前复现了“原有 90 张恢复被报成 +90”；修复后覆盖缺失凭证、空列表、仅有其他物品、未初始化、读取期间开始刷新及实例替换。
- 连续三轮模拟刷新不记录补充，不产生预测样本；刷新期间实际各增加 1 张时，只记录普通和表情凭证各 +1。其他物品变化不产生凭证事件。
- 包装验证脚本：`build/v1.1.14/verify_release.py`；检查结果：`build/v1.1.14/verification.json`。检查两份可执行文件的代码与当前源码一致、Windows 版本及依赖，并验证 CLI 版本和帮助入口，以及真实 Tk 界面的加载与数量恢复显示。
- 本轮使用模拟库存和模拟 Worker，未进行实机自动换装、长期补充周期或主动开箱验证。
