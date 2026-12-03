# humanops — 可复用的拟人化 GUI 自动化底层内核

`humanops` 把“高精度本地感知 + 物理级拟人化输入 + 统计学自检闭环”封装为五层可插拔的底层自动化内核，既可直接支撑桌面/浏览器 RPA，也可作为本地 LLM / Computer-Use Agent 的低延迟执行底座。全库坚持**强兼容性优先**（零特定 OS 版本绑定，全部基于标准 API 与能力探测无感降级）。

## 核心架构特性

1. **去全局化运行时上下文与安全护栏 (`HumanOpsContext`)**：
   - 通过 `contextvars` 完整隔离 `Persona`、`Session`、`RNG`、`Backend`、`trace` 与光标状态 `last_pos`。
   - 支持前景窗口守卫（`target_hwnd` + `on_focus_lost="raise" | "refocus" | "pause"`）、中途取消令牌（`cancel_event`）、敏感输入脱敏（`redact=True`）及轻量级后台急停热键（`EmergencyStopWatcher`）。
2. **可插拔输入后端 (`InputBackend`) 与防卡死守卫**：
   - `SendInputBackend`：原生 Win32 `SendInput`，支持多屏负坐标虚拟屏急停、亚像素残差累加器、扩展键扫描码（`KEYEVENTF_EXTENDEDKEY`）、非 BMP Unicode UTF-16 代理对（emoji 等）与真实 `WHEEL_DELTA=120`；非 Windows 环境自动降级。
   - `HIDBridgeBackend`：物理 USB HID 硬件模拟适配层，内置基于 `position_fn` 的闭环增益自校准，自动抵消系统鼠标灵敏度与加速曲线影响。
   - `hold_key` / `hold_mouse` + `atexit` 自动释放，杜绝异常中断导致修饰键卡死。
3. **高保真行为物理引擎与异步解耦 (`plan.py`)**：
   - `plan_move_to()` / `plan_type()` / `plan_scroll()` 纯函数事件流生成器与 `run_plan()` / `run_plan_async()` 执行器解耦，原生支持 `asyncio`、取消令牌与毫秒级无侵入测试。
   - `mouse.py`：~125Hz 窄抖动硬件轮询节拍（通用 `timeBeginPeriod(1)` + 自适应低开销尾自旋）、最小急动度 + 2/3 幂律、`Target` 内安全二维高斯落点分布与平滑多步按下微滑移。
   - `typing.py` / `typing_ime.py`：`key_dynamics=True` 完整覆盖字母、数字、空格、回车、标点及大写 `Shift` 组合时序与异手交替重叠；拼音输入支持 QWERTY 邻键手误与 `redact=True` 脱敏。
   - `_clipboard.py`：锁冲突退避重试、粘贴前后自动备份还原、保留非文本剪贴板安全边界、支持 `sensitive=True` 排除 Windows 剪贴板历史。
4. **低延迟并发本地感知与可插拔 `Finder`**：
   - `vision.py`：Per-Monitor DPI 自适应降级、线程本地化 `mss` 极速抓帧（并发安全）、零多余拷贝灰度 `CachedOCR` + 脏块比例超限短路 + 模板匹配高置信度早退出。
   - `locate.py`：支持 `Locator.register_finder(finder, priority=...)` 可插拔感知策略（便于接入本地 VLM）、`locate_all(parallel=True)` 线程池并发感知、`act_and_verify()` 默认 `retries=0` 防非幂等误重试 + `verify_region` 区域校验、Agent/MCP 就绪的 `ScreenMap`。
   - `omni_bridge.py`：真实超时、stderr 环形诊断、`weakref.finalize` 防 GC 泄漏、动态环境变量路径与白名单校验、带图标感知哈希（dHash）的 LRU 描述缓存及可选 `shared_memory` 零 Base64 IPC。
5. **匿名校准与统计学自检门禁 (`calibrate.py` / `audit.py`)**：
   - `calibrate.record()` 仅记录匿名按键类别与按压时序，绝不落盘明文字符。
   - `audit.audit_trace()` 覆盖轨迹倒退率、采样间隔分布、15.625ms 时钟栅格量化、瞬移速度尖峰、按键驻留与 0ms dwell 占比、点击落点熵及双样本 KS 检验。

## 安装

```bash
pip install -e .
# 按需安装可选能力
pip install -e ".[ocr,uia,fast-capture,ime,qa]"
```

## 快速上手

```python
import humanops
from humanops import HumanOpsContext, Locator, act_and_verify, audit

with HumanOpsContext(dry_run=True, seed=42) as ctx:
    trace = ctx.start_trace()
    humanops.start_session()
    t = humanops.Target(400, 300, 120, 40, label="提交")
    humanops.human_click(t)
    humanops.human_type("Hello World!", key_dynamics=True)
    report = audit.audit_trace(trace)
    print(report.passed, report.to_dict())
```

## 验证与测试

```bash
pytest
# 或直接逐个运行
python tests/test_kernel.py
python tests/test_optimizations.py
python tests/test_typing_correctness.py
python tests/test_persona.py
python tests/test_virtual.py
python tests/test_layout_usecases.py
```

## 安全与合规

- 保留虚拟屏左上角 FAILSAFE 急停与可选后台急停热键（`EmergencyStopWatcher`），任何中断都会自动释放所有已按下的修饰键与鼠标按键。
- 使用前提：仅用于操作本人或已明确授权的账号与设备，遵守目标平台服务条款。
