# 八岐大蛇配置

“御魂任务”保留旧内部字段名 `next_day_orochi_config`，避免破坏历史配置。

- “御魂任务选择”只用于快捷填写挑战层数和限制挑战次数，选项为“不选择”、拾层30次、悲鸣30次、神罚50次、神罚120次。
- 新配置默认“不选择”，运行时直接使用下方层数、次数；仍同时受限制时间约束。
- 在配置保存接口中选择预设，会一起保存对应层数和次数。手动编辑层数或次数时自动切回“不选择”。重新获取任务配置即可得到全部更新后的字段。
- 旧固定预设在加载时落实为对应层数和次数。旧“无限循环”“只执行一次下面的配置”“本次不执行，设置明天运行(拾层-30)”迁移为“不选择”，保留自定义层数和次数；旧跳过选项不再具有跳过本轮的作用，需要暂停任务时使用调度器开关。
- 计划不再指定次日时间，成功和失败统一交给通用调度器。原“启动时间”隐藏并仅用于迁移：调度器缺少 `server_update` 时沿用旧值；已有显式字段（包括09:00）始终保留。
- 调度器用 `next_run` 保存本次计划。下次成功后按所选[定时规则](TASK_SCHEDULE.md)计算，按天定时及跨日定时使用 `server_update`，09:00 同样生效。失败时单独按重试间隔计算。
- 更换御魂按最终挑战层数选择方案，壹至玖层没有专用方案时不调用切换。

## 宠物喂养

- “执行庭院事务”和“是否执行一次御魂”分别控制两个步骤，默认都开启。关闭庭院事务仍可单独打魂十。关闭御魂不会提前独立的八岐大蛇任务。
- 旧配置的 `pets_happy`、`pets_feast` 任一开启即开启庭院事务。只提供一项时沿用该项，显式 `pets_courtyard_affairs` 优先。读取不改写旧文件，导入或编辑宠物选项时转换为新字段。
- 每日琐事和宠物喂养在确认领取成功或暂无可完成事务后，把完成时间按配置名写入 `config/activity/idle.sqlite3` 的 `CourtyardAffairs` 记录。仅宠物任务检查，距离完成不足一小时跳过庭院事务，继续判断御魂开关。跳过不刷新时间。恰好满一小时、没有记录或时钟回退至记录之前均正常执行。
- 返回庭院失败或事务未确认时停止宠物任务，不标记完成。已完成的事务不会因后续魂十失败丢失记录。
- 宠物喂养启用“是否执行一次御魂”时，固定挑战拾层一次。换御魂沿用八岐大蛇的切换开关和“魂十切换御魂”方案，不使用真蛇方案。
- 宠物魂十战斗返回后继续截图处理延迟出现的“发现宝藏”和普通奖励，确认挑战按钮稳定出现至少1秒后才结束任务，避免奖励弹窗挡住下一任务。结算等待最多30秒，超时在宠物任务内抛出卡死异常，不交接到下一任务；保留设备卡死检测。

离线验证：

```powershell
.venv\Scripts\python.exe -m unittest dev_tools.test_pets_config dev_tools.test_scene_click_timing dev_tools.test_pets_settlement dev_tools.test_orochi_config dev_tools.test_config_template dev_tools.test_task_schedule dev_tools.test_schedule_api dev_tools.test_task_startup dev_tools.test_server_startup -q
.venv\Scripts\python.exe dev_tools/check_i18n.py
.venv\Scripts\python.exe -m pip check
```

以上验证不操作设备，不代表游戏内流程或前端交互已经实测。
