# 契灵组队与邀请等待

本次采用 [YYS 的结契失败处理](https://gitee.com/pattering-rain/yys/commit/b61ac8bab35463aa9164f733b2dc3910ad7bf832)、[已在队伍中提示](https://gitee.com/pattering-rain/yys/commit/74db1305f77c86a9383c87d7ca94db3f60d68f57)和[建房、接受邀请及交接修复](https://gitee.com/pattering-rain/yys/commit/f5410cec9c84692331ff03c3b4b22fd11a0a4749)。参考提交为 `run_now` 分支的 [95deac5](https://gitee.com/pattering-rain/yys/commit/95deac5f4787d785429e146794bba175065c0e2e)。保留本地组队人数复核、点击反馈和调度规则，不需要迁移配置。

## 队长

- [契灵求援](../tasks/BondlingFairyland/script_task.py)使用 15 秒总时限。求援入口按导航规则补点，创建面板优先于通用确认。私有状态、创建、附加确认和进房使用剩余时间。创建只提交一次，创建按钮消失且房间标志连续出现 0.25 秒才算成功。
- [公共邀请](../tasks/Component/GeneralInvite/general_invite.py)从确认邀请界面开始计算 `invite_config.wait_time`，包含首次选人、补邀、等人和挑战确认。新房间首次邀请后每 20 秒检查补邀，原房间每 30 秒检查。到期停止，不追加等待时间。人数超出房间容量不发送邀请。
- 房间入场动画结束后，两次人数判断至少间隔 0.3 秒。提交挑战前复查房间、空位和挑战按钮。提交后房间标志和对应按钮均消失，且无遮挡连续 0.25 秒才确认已离开房间。交接只等人，不点挑战。
- 捕捉成功后重新求援，未捕获时等待原房间。达到次数时，末次邀请确认到人后留 3 秒给队员，再退出。即使末局捕捉失败，成功交接或达到任务时长上限也能正常结束。初次、续战或交接邀请失败时终止本次任务，禁止切换角色。

## 队员

契灵和御魂共用 `run_member_battles`。每一场从等待邀请开始计算 `wait_time`。接受、入房、等待开战使用同一个截止时间。单次接受最多观察 5 秒，未确认入房时继续等，不推送失败。持续可见的同一条邀请不反复提交。识别到寄养邀请时跳过。

确认进入准备或战斗后才处理对局。队长秒开时可直接接管。仅实际处理一局后才开始新一轮等待，接管返回 `None` 不刷新时限。正常截图仍执行设备卡死检测，接受点击清掉长等待标记时仅恢复该标记。

| 场景 | 结果 |
|---|---|
| 邀请或开战总等待到期 | 通知一次。契灵按失败结束，御魂向任务入口返回失败 |
| 确认房间已解散 | 契灵普通队员完成，轮换模式交还上层处理。过渡空帧不算解散 |
| 契灵出现“结契失败” | 等待队友或结算，不点状态文字，不在该画面随机滑动。真正的放弃按钮仍可处理 |
| 达到御魂次数或时长上限 | 按原任务完成，保留宠物奖励检查 |

契灵失败使用 `set_next_run(..., finish=False, success=False)`。定时模式按配置的失败间隔安排重试，手动和闲时模式沿用 [公共调度规则](TASK_SCHEDULE.md)，不会改写定时计划。

## “已在队伍中”遮挡

只在组队流程识别该提示。等待期间不选“返回旧队伍”或“退出当前队伍”，不把下层标志当作入房、人数满足或开战的依据，也不暂停计时。样图来自上述 YYS 提交。

| 1280 × 720 回放 | 匹配结果 |
|---|---|
| [旧队伍提示](../tests/assets/orochi_already_in_team_popup_1280x720.png) | 提示匹配 1.000，底层房间标志仍有 0.9998 |
| [棋局退出框](../tests/assets/chess_exit_ui_1280x720.png) | 提示模板得分 0.8875，低于组队流程采用的 0.90 阈值 |

素材和识别区域沿用上游。未引入阶梯随机补邀、暂停卡死检测、低帧率配置或御魂结算改动。

## 离线回归

```powershell
.\.venv\Scripts\python.exe -B -m unittest dev_tools.test_bondling_team dev_tools.test_team_scene dev_tools.test_team_room_occupancy dev_tools.test_team_task_entrypoints dev_tools.test_team_zone_selection dev_tools.test_task_click_feedback dev_tools.test_click_review dev_tools.test_courtyard_refresh -q
.\.venv\Scripts\python.exe -B -m unittest discover -s dev_tools -p "test_*.py" -q
.\.venv\Scripts\python.exe -B -m dev_tools.audit_clicks --details
.\.venv\Scripts\python.exe -B dev_tools/check_i18n.py
.\.venv\Scripts\python.exe -B -m pip check
```

[组队专项测试](../dev_tools/test_bondling_team.py)使用截图、模拟操作和虚拟时钟验证分支。尚未在游戏中验证双账号交接、不同皮肤和网络延迟下的实际表现。
