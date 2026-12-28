# 运行稳定性与配置一致性优化

本轮优化针对离线审查已确认的故障场景，不改变游戏任务的目标、奖励完成条件或资源限制。

## 配置保存与热更新

`ConfigModel` 保存加载或上次成功保存时的序列化快照。显式保存仅将本实例实际改变的字段合并到磁盘最新 JSON；读取、合并与原子写入共用同一个跨进程文件锁。不同任务、同一配置组的不同字段及未识别的旧字段互不覆盖。同一字段由最后一次实际修改该字段的写入决定；列表按完整字段更新。普通查询、`running_task` 和没有字段变化的重复保存不写盘。

空闲监听使用设备号、文件身份、纳秒修改时间和文件大小，按“不相等”判断变化。基准取自模型读取之前，因此同秒保存、原子替换、时间戳回退和读取后进入等待前的保存均能唤醒调度。新建任务配置对象时，共享设备同步绑定新对象；设备序列号、已连接设备和进程级低配模式仍需停止配置后重新启动。

## 任务故障恢复

### 前端重启后的子进程启动失败（2026-11-13）

当天10:08日志记录到连续三次任务子进程以120退出，均未进入超鬼王普通流程。
前端已重启而旧后端仍存活，子进程继承的控制台输出管道已失去读取端。
离线关闭stdout/stderr的对照探针中，未保护的日志模块导入以120退出，
保护后为0；因此不能将这次进程启动失败归为驻守开关或门票识别错误。

`module/base/console_stream.py` 在日志初始化之前保护stdout/stderr；输出、刷新
或句柄查询因断管/无效句柄/关闭流失败时，仅将该控制台流转向空设备。
不关闭其他库持有的原句柄，正常控制台输出、独立文件日志及实时日志管道保留。
后台留存时前端退出不再使后续spawn工作进程因控制台日志退出。
旧后端需重启一次加载保护；不自动启动任务、不消费待执行请求。

`dev_tools.test_console_streams` 包含正常流、断管、无效句柄、关闭流、重复安装，
以及关闭父进程输出后真实spawn的离线就绪/退出探针；不创建设备或运行游戏。
本次503项离线回归，501项通过、2项跳过；翻译覆盖701键、依赖及改动空白检查通过。
旧后端通过现有关闭接口退出，新后端将控制台重定向至独立文件后启动，避免继续依赖
前端进程的输出管道；未自动启动任务，游戏内普通清票仍待用户验证。

- 道馆临时导航关系在整个任务流程的 `finally` 中恢复，保留原有额外边与按钮对象；反复换御魂不覆盖最初快照。任务成功、异常及退出都执行幂等清理。
- 道馆普通/未知馆内阶段无进展上限为 60 秒，已确认的集结、冷却及馆主等待等阶段为 300 秒；不再每 50 秒清空卡死计时，内层战斗仍沿用原有检测。
- 百鬼棋局现采用 [YYS 的回目和商店流程](CHESS_YYS.md)。旧版独立的 300 秒进展计时和购买经验单次提交限制已移除。当前版本在局内标记全部消失时计时，购买经验后根据金币变化决定是否重试。

## 图像与 OCR RPC

`ImageServerHost`、`OcrServerHost` 默认均为 `127.0.0.1`。本机使用无需改变用户配置；需要其他机器访问时才显式配置监听地址，并限制可访问该端口的设备。HTTP 的监听地址不影响 RPC 的监听地址。

图像帧、模板和 OCR 请求使用有大小限制的数字数组协议，不再反序列化 pickle。升级后需要同时重启后端及任务配置，使客户端和 RPC 服务使用同一协议；其他目录中运行的旧 RPC 服务不能直接混用。

双方通过 `get_server_info().image_protocol` 确认协议版本 `oas-image-v1`。不兼容时报告明确的更新/重启原因并关闭客户端连接，不向旧服务发送新格式数据。

日志归属保留完整配置名，包括下划线。设置操作日志只记录字段路径，API 请求、查询、响应和错误日志对敏感值脱敏。

### OCR 推理资源与慢请求

每个 OCR 工作线程按需加载独立模型，检测与文字识别各有自己的 ONNX Runtime 会话。服务启动时按进程允许使用的逻辑处理器数分配推理线程，无法读取时使用系统报告的逻辑处理器数。计算预算取一半向下取整，至少 1。默认 `OcrServerWorkerCount=0` 时使用 1 个工作线程，预算达到 12 时允许 2 个。显式指定的正数继续有效。各工作线程平分预算，每个会话的 `intra_op_num_threads` 最少 1、最多 6。这个参数控制单个算子内部的并行度，服务进程还有通信和模型管理等线程。见 [ONNX Runtime 线程说明](https://onnxruntime.ai/docs/performance/tune-performance/threading.html)。

换魂、列表和单行文字使用不同尺寸的输入。PP-OCRv6 medium 的检测和识别会话关闭 `enable_mem_pattern`，保留 CPU 内存池与缓冲区复用，避免按输入形状保存多套内存规划。small 沿用原设置。Windows 从 `server.py` 启动的 `ocr_server` 子进程在首次导入 NumPy 前默认设置 `OPENBLAS_NUM_THREADS=1`，减少额外线程及私有提交量。已设置 `OPENBLAS_NUM_THREADS`、`GOTO_NUM_THREADS` 或 `OMP_NUM_THREADS` 时尊重原配置。主进程、图像服务和任务进程的环境不变。见 [ONNX Runtime 会话选项](https://onnxruntime.ai/docs/api/python/api_summary.html#onnxruntime.SessionOptions.enable_mem_pattern) 和 [OpenBLAS 环境变量](https://www.openmathlib.org/OpenBLAS/docs/runtime_variables/)。

内存对照应让两个进程从相同的模型、预热和截图序列开始，分别记录工作集、私有提交量和峰值。Windows 可回收工作集中的页面，长时间运行的旧进程与刚预热的进程不能只按一次采样判定内存增量。私有提交量与当前物理占用不能相加。见 [Windows 工作集说明](https://learn.microsoft.com/en-us/windows/win32/memory/working-set)。

Windows 独立 OCR 服务只在接通外部电源、系统节能关闭且进程由系统自动管理时，在处理识别请求期间临时关闭该进程的执行速度节流。最后一个并发请求结束或报错时恢复自动管理，保留期间的手动策略变更。使用电池、已指定进程策略或接口不可用时沿用系统设置。不改变系统电源计划、进程优先级或 CPU 亲和性。见 [Windows 进程电源调度接口](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-setprocessinformation)。

后台重启后检查启动日志或 `get_server_info()` 返回的 `scheduler.worker_count` 和 `scheduler.intra_op_num_threads`。既有客户端协议、识别模型、置信度阈值和低配模式缓存规则保持不变。服务从入队到完成耗时达到 1 秒的成功请求，最多每 30 秒输出一次「OCR 慢请求」。排队、模型获取、识别及写日志分别计时，不含客户端和传输。进程 CPU 时间统计模型获取后到识别完成期间各线程累计用时，包含并发工作，可能超过实际等待时间。诊断行不含识别文本或图像。原有 OCR 调试保存开关独立生效。

离线回归运行 `.venv\Scripts\python.exe -m unittest dev_tools.test_ocr_runtime dev_tools.test_rpc_image_wire dev_tools.test_switch_soul_slow_ocr dev_tools.test_server_startup dev_tools.test_runtime_startup -q`。实测时用同一批本地截图交替比较预热后的耗时、进程 CPU 时间、文字、置信度与识别框。单凭相邻 OCR 保存时间无法判定历史请求的调度状态或推理时长。

## 功能边界

真实任务边界定义在 `module/config/capabilities.py`。百鬼夜行保留公开配置模型以读取旧配置，但从菜单、定时/手动/闲时队列和执行入口隔离；旧客户端请求立即执行会收到原因。现有字节码封装不在正常调度或菜单导入路径中执行，等待公开实现后再单独接入。当前工作树没有 `module/compat/`，不得将历史文档中的路径作为已实现功能。

## 离线验证

新增回归覆盖配置旧快照、多线程和真实 spawn 进程并发保存、同秒与反向时间戳、设备配置重绑、任务边界、道馆导航清理、棋局周币识别、结算返回与局内标记丢失超时、RPC 协议拒绝非法数据及日志脱敏。

对应新增模块为 `test_config_consistency`、`test_capabilities`、`test_dokan_runtime_safety`、`test_chess_runtime_safety`、`test_rpc_image_wire` 和 `test_log_privacy`。

```powershell
.venv\Scripts\python.exe -m unittest discover -s dev_tools -p "test_*.py" -q
.venv\Scripts\python.exe dev_tools/check_i18n.py
.venv\Scripts\python.exe -m pip check
```

上述检查不连接设备或运行游戏。真实 OCR、网络连接和游戏长时间运行需要另行实测。

2026-10-24 验证：当前工作树（含原有尚未提交功能）的 565 项离线测试通过，702 个中文翻译键覆盖与 `pip check` 通过；本轮独立提交的源码与原模板从 Git 对象加载，471 项离线测试通过，未将既有未提交功能混入本轮提交。
