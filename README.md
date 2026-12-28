# OnmyojiAutoScript-oYe

为《阴阳师》提供任务调度、模拟器控制和图像识别的 Python 后端。配套的 [OASX-oYe 桌面客户端](https://github.com/oYe486/OASX-oYe) 通过 HTTP 和 WebSocket 读取配置、提交任务并显示实时日志。

| 你想做什么 | 从哪里开始 |
| --- | --- |
| 安排日常、悬赏或副本任务 | [调度规则](docs/TASK_SCHEDULE.md) · [闲时任务](docs/IDLE_EXECUTION.md) |
| 立即执行某项任务或查看排队情况 | [手动执行](docs/MANUAL_EXECUTION.md) |
| 检查服务启动、连接和依赖 | [运行说明](docs/RUNNING.md) · [前端部署](docs/FRONTEND_DEPLOY.md) |
| 了解版本检查与更新条件 | [项目更新](docs/PROJECT_UPDATE.md) |

## 在 Windows 上启动

准备 64 位 Python 3.10、Git 和可用的安卓模拟器。以下命令在 PowerShell 中运行。已有虚拟环境和配置的用户可以直接执行最后一行启动命令。

~~~powershell
git clone https://github.com/oYe486/OnmyojiAutoScript-oYe.git
cd OnmyojiAutoScript-oYe
py -3.10 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (!(Test-Path config/deploy.yaml)) { Copy-Item deploy/template config/deploy.yaml }
.\.venv\Scripts\python.exe server.py --host 127.0.0.1 --port 22288
~~~

1. 在浏览器打开 [本机服务检查页](http://127.0.0.1:22288/test)。若端口被占用，换一个空闲端口，并在客户端填写相同地址。
2. 打开 OASX-oYe，连接 `http://127.0.0.1:22288`，选择或新建配置，确认模拟器设备和截图可用。
3. 需要文字识别时，请先检查 [OCR 依赖](requirements-ocr.txt) 和本机模型。仓库不包含本机虚拟环境及完整 OCR 模型。即使控制面板能连接，缺少模型时识别任务仍会失败。

使用前端托管服务时，请在 `config/deploy.yaml` 中核对 `Deploy.Webui.WebuiHost` 和 `WebuiPort`。建议使用 `127.0.0.1` 和 `22288`，避免重复启动服务。自动更新默认关闭，启用前请核对更新来源。

## 维护与反馈

- `server.py` 启动服务，`module/server/` 提供接口，`module/device/` 管理设备，`tasks/` 存放任务及其识别素材。
- 在仓库根目录运行 `.\.venv\Scripts\python.exe -B -m unittest dev_tools.test_server_startup dev_tools.test_schedule_api` 检查服务与调度接口。
- 单独运行 MQTT 联调示例时，通过环境变量 `OAS_MQTT_BROKER`、`OAS_MQTT_USERNAME`、`OAS_MQTT_PASSWORD`、`OAS_MQTT_CA` 提供连接信息和 CA 文件路径。
- [报告问题](https://github.com/oYe486/OnmyojiAutoScript-oYe/issues) 时请附上版本、任务名、复现步骤与脱敏后的报错。请勿提交个人配置、登录信息或原始诊断包。

## 来源与许可

本项目是 [OnmyojiAutoScript](https://github.com/runhey/OnmyojiAutoScript) 的社区维护版本，参考 [xylolit-mu 的分支](https://github.com/xylolit-mu/OnmyojiAutoScript)、[YYS](https://gitee.com/pattering-rain/yys) 和 [AzurLaneAutoScript](https://github.com/LmeSzinc/AzurLaneAutoScript)。感谢上游开发者及测试者。移植记录见 [upstream](upstream/)，完整开发历史见 [Gitee](https://gitee.com/oYe486/onmyoji-auto-script)。

项目采用 [GNU GPL v3.0](LICENSE)。请遵守游戏服务条款，自行评估自动化操作给账号带来的风险。
