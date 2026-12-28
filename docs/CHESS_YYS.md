# 百鬼棋局同步说明

2026-12-27 按 [YYS 的 run_now 分支提交 95deac5](https://gitee.com/pattering-rain/yys/commit/95deac5f4787d785429e146794bba175065c0e2e) 整体替换百鬼棋局。棋局版本、Git 目录对象和专用素材校验值见[棋局来源清单](../upstream/chess_yys_20261227.json)。其他任务沿用各自的来源记录。

## 升级后如何执行

- 选择定时执行或手动执行。旧闲时配置保留原值，显示“待适配”，不会开局。程序不删除历史进度，也不使用历史停刷记录推迟定时任务。
- 可选阵容为七角山、海国、大江山、狐妖、冥府、流火和荒川。读取旧版反击姑获鸟时按上游默认七角山运行，保留次数与其他选项。单纯加载配置不写回。
- 勾选“刷满鼬乐币”后，在开局前和整局返回大厅后检查本周栏。首个有效读数为 600/600 即通知并结束本次执行。读数无效时最多识别三帧，旁边的额外币栏上限为 1500。定时模式照常安排下次运行。
- 勾选“保段位”后获得前四名会安排三次主动退出，即使已达到执行次数也会继续。成功的主动退出不计入局数，退出途中自然结算按正常对局处理。剩余退出次数仅在本次执行中保留。启用满币退出时，开局前的满币检查仍可结束任务。

## 同步范围

[任务目录](../tasks/Chess) 的 396 个文件和 [GameUi 页面目录](../tasks/GameUi/page) 中的 13 个棋局文件与该提交逐字节一致。公共 [assets.py](../tasks/GameUi/assets.py) 内 12 条棋局识别规则也与上游一致。旧库存跟踪、专用阵容、闲时适配和独立的全局退出流程已移除。

局内退出与结算由 [battle_navigation.py](../tasks/Chess/runtime/battle_navigation.py) 处理。支持圆形和方形退出入口，结算中优先关闭奖励弹窗，首次确认大厅后等待 5 至 6 秒再截图复核。公共登录恢复保留本地入口，识别到棋局奖励时先关闭遮挡。公共刷新图标改名为 `I_COMMON_REFRESH`，现世年兽仍使用原图，棋局商店使用自己的 `I_REFRESH`。

## 保留的上游行为和风险

- [流火阵容](../tasks/Chess/strategy/lineup_strategy.py) 将天火命铃彦姬和梦山白藏主都配置在 7 号位。这里保留上游值，两者同场时可能争用位置。
- [回目循环](../tasks/Chess/script_task.py) 会刷新设备卡死计时，所有标记持续消失 25 秒会报错。若标记仍可识别但画面冻结，旧版 300 秒无进展保护不再生效。
- [商店逻辑](../tasks/Chess/runtime/economy.py) 按金币变化确认购买经验，读数未达到预计扣款时一次调用最多点击两次。扣款显示延迟可能造成重复购买。

## 离线验证

上游四个测试模块原样放入 `dev_tools`，十张截图保留在 `tests/assets`。本地用例覆盖阵容、商店素材、周币、保段位、登录恢复与旧配置。使用项目自带的 PP-OCRv6 medium 模型复核两张大厅样图，周币分别识别为 600/600、390/600，额外币分别为 600/1500、100/1500。第二张有说明弹窗，仅用于验证读数。

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s dev_tools -p "test_chess*.py" -q
.\.venv\Scripts\python.exe -B -m unittest discover -s dev_tools -p "test_*.py" -q
.\.venv\Scripts\python.exe -B dev_tools/check_i18n.py
.\.venv\Scripts\python.exe -B -m pip check
```

本次未连接设备或启动游戏。上游桌面拖动测试使用模拟窗口消息，本次未引入新的设备后端。
