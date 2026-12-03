# humanops — 可复用的拟人化 GUI 自动化底层内核

`humanops` 把“高精度本地感知 + 物理级拟人化输入 + 统计学自检闭环”封装为五层可插拔的底层自动化内核，既可直接支撑桌面/浏览器 RPA，也可作为本地 LLM / Computer-Use Agent 的低延迟执行底座。

## v0.2 内核架构升级

1. **去全局化运行时上下文 (`HumanOpsContext`)**：通过 `contextvars` 隔离 `Persona`、`Session`、`RNG`、`Backend` 与 `trace`，支持多上下文并发与零副作用测试，同时 100% 兼容原有顶层便捷 API。
2. **可插拔输入后端 (`InputBackend`) 与防卡死守卫**：
   - `SendInputBackend`：原生 Win32 `SendInput`（相对位移 `MOUSEEVENTF_MOVE` + 亚像素残差累加器、硬件扫描码 `KEYEVENTF_SCANCODE`、`KEYEVENTF_UNICODE` 兜底、真实 `WHEEL_DELTA=120`），配合 `winmm.timeBeginPeriod(1)` 解除 15.6ms 时钟量化。
   - `HIDBridgeBackend`：预留物理 USB HID 硬件模拟适配层，上层运动与打字算法零改动。
   - `hold_key` / `hold_mouse` + `atexit` 自动释放，杜绝 `FailSafe` 或异常中断导致修饰键卡死。
3. **高保真行为物理引擎**：
   - `mouse.py`：修复逐帧偏度重采样，~125Hz 连续最小急动度曲线 + 2/3 幂律 + `Target` 内安全二维高斯落点分布 + 按下期微滑移。
   - `typing.py` / `typing_ime.py`：支持按键驻留时长（Dwell Time）与异手交替键重叠（Key Rollover）；修复拼音 `lognormal` 无量纲 `sigma`。
   - `scroll.py`：逐格 `±120` 硬件脉冲 + 指数减速甩动惯性；`wait.human_read_pause()` 支持按 `layout` 文本密度联动阅读停顿。
   - `_clipboard.py`：锁冲突退避重试、粘贴前后自动备份还原、支持 `sensitive=True` 写入 Windows 剪贴板历史排除标记。
4. **低延迟本地感知与闭环执行**：
   - `vision.py`：升级 Per-Monitor DPI Awareness V2、可选 `mss` 极速抓帧、向量化 `CachedOCR`（`cv2.absdiff` + 边界扩裁 + IoU 去重）。
   - `locate.py`：单次定位内 `Frame` 复用、多屏负坐标裁剪修复、闭环原语 `act_and_verify()`、面向 Agent/MCP 的 `ScreenMap`（Set-of-Mark）。
   - `layout.py`：4x 降采样 + `uint32` 位打包极速背景提取、深色模式前景取色修复、自底向上唯一行归属与 `LayoutDocument`。
   - `omni_bridge.py`：独立 reader 线程真实超时、`stderr` 环形诊断缓冲、IPC 预缩放与 `atexit` 自动回收。
5. **匿名校准与统计学自检门禁 (`calibrate.py` / `audit.py`)**：
   - `calibrate.record()` 仅记录匿名按键类别与按压时序，绝不落盘明文字符。
   - `audit.audit_trace()` 提供轨迹倒退率、采样间隔分布、按键驻留时长、点击落点熵及双样本 KS 检验，量化回归拟真度。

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
    humanops.human_type("hello world", key_dynamics=True)
    report = audit.audit_trace(trace)
    print(report.passed, report.to_dict())
```

## 验证与测试

```bash
pytest
# 或直接逐个运行
python tests/test_kernel.py
python tests/test_typing_correctness.py
python tests/test_persona.py
python tests/test_virtual.py
```

## 安全与合规

- 保留左上角 `(0, 0)` FAILSAFE 急停，且任何中断都会自动释放所有已按下的修饰键与鼠标按键。
- 使用前提：仅用于操作本人或已明确授权的账号与设备，遵守目标平台服务条款。
