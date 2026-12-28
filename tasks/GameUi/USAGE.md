# GameUi 使用说明

## 当前任务入口

菜单任务通过 `tasks.<任务名>.script_task` 加载。公共导航使用 [game_ui.py](game_ui.py) 中的 `GameUi`，公共页面和 `PageRegistry` 定义在 [page.py](page.py)。两者与任务共用调度器传入的设备。

```python
from module.exception import GameStuckError
from tasks.GameUi.page import page_main

if not self.ui_goto_page(page_main):
    raise GameStuckError('未能确认庭院')
```

- `ui_get_current_page()` 识别并记录当前页面。`ui_goto_page()` 会先识别当前页，再调用 `ui_goto()` 执行路径。导航失败后终止依赖目标页面的操作。
- 页面使用 `Page(check_button, chinese_name=...)` 定义，通过 `source.link(button=..., destination=...)` 登记方向。页面按赋值语句左侧的名称注册。任务临时改路由时注意共享对象的隔离与恢复。
- 进入庭院时复核已适配背景。登录页到庭院走 `LoginHandler`，等待 16+ 图标位置连续稳定 2 秒，沿用当前区服。详见[庭院导航](../../docs/COURTYARD_NAVIGATION.md)和[游戏启动](../../docs/GAME_STARTUP.md)。
- 百鬼棋局的局内退出与结算返回统一由 [battle_navigation.py](../Chess/runtime/battle_navigation.py) 处理。公共登录只处理大厅及结算遮挡，见[同步说明](../../docs/CHESS_YYS.md)。

## 旧页面清理

已移除未接入菜单任务的旧全局页面表及其专用页面定义。六道之门的椒图和觉分别使用 `tasks.SixRealms.moon_sea.moon_sea` 和 `tasks.SixRealms_jue.moon_sea.moon_sea`。旧版孔雀国和另一套月之海页面代码不参与这两个模式。

目录中的 `navigator.py`、`page_definition.py` 和 `session.py` 属于另一套接口。当前任务不会通过它们扫描或注册公共页面。维护现有任务时，按上面的入口核对实际使用的素材与链接。

## 离线检查

在仓库根目录执行以下命令，使用模拟设备对象检查任务实例化和导航回放。

```powershell
.venv\Scripts\python.exe -m unittest dev_tools.test_task_startup dev_tools.test_server_startup dev_tools.test_login_device dev_tools.test_navigation_feedback dev_tools.test_courtyard_navigation dev_tools.test_chess_exit dev_tools.test_six_realms_idle dev_tools.test_meta_demon_cross_task_isolation -q
```
