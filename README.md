# humanops — 拟人化 GUI 自动化原子操作库

把"让 RPA 操作像真人"拆成一组可组合的原子操作。所有真实 OS 调用都经过
`_backend.py` 单一出口，支持干跑模式（只打日志、不碰屏幕）。
拟人化基于运动控制与输入行为研究的事实：Fitts 定律（含目标宽度）、最小急动度
速度曲线、2/3 幂律（转弯减速）、对数正态反应时、8-12Hz 生理性震颤、
digraph 打字节奏、节奏自相关、延迟纠错等。

## 定位层：往哪里操作

所有查找器返回统一的 `Target`（包围盒 + 置信度 + 语义名 + 来源），动作层
只消费 `target.center`。查找链按可靠度降级：

```python
from humanops import Locator, locate, debug_png

loc = Locator(window_title="记事本")     # 限定窗口：截图自动裁剪到窗口区域
t = loc.locate("登录")                    # UIA → OCR(本地 RapidOCR) → 模板
t = loc.locate("用户名", anchor="right")  # OCR 找标签，点击它右侧的输入框
t = loc.locate("保存按钮", use_template="assets/save_btn.png")  # 模板匹配
t = loc.locate_until("提交", timeout=20)  # human_wait_for 耐心曲线轮询
elems = loc.locate_all()                  # 全景：UIA + OCR + 轮廓融合去重
debug_png(elems, "page_map.png")          # 质检标注图（显式调用才落盘）
```

引擎与依赖（全部可选、本地处理、零网络请求）：

| 引擎 | 依赖 | 实测耗时 | 用途 |
|---|---|---|---|
| UIA 可访问性树 | `pip install uiautomation` | 单查询 ~0.1-3s（早退出 + 自适应时限） | 首选：语义化、精确、应用不可感知；返回前用小裁剪 OCR 自证，防陈旧树"幽灵命中" |
| OCR 文字 | `pip install rapidocr-onnxruntime` | 冷 2-15s；**差分缓存后空闲轮询 0.06s / 脏块 0.7s** | 找文字标签；rapidfuzz 模糊匹配容错误读；anchor 邻域推断 |
| **OmniParser** | `omni_env/` 隔离 venv（见下） | **DML GPU 0.1s/屏**（CPU 0.36s 兜底） | 检测可交互元素（含**纯图标按钮**），locate_all 默认枚举器、locate 确认者 |
| 模板匹配 | opencv（已装） | <0.1s | 已知外观的图标/按钮，带缩放搜索 |
| 轮廓分割 | opencv（已装） | ~0.1s | OmniParser 不可用时的极速兜底 |

### OmniParser 部署（隔离 venv，GPU 主力）

检测模型：微软 OmniParser-v2 `icon_detect`（YOLOv8，AGPL），ONNX 推理。
设备自动选择：cuda → **dml**（A 卡/核显，实测 RX 5700 XT 0.1s/屏）→ cpu。

```bash
python -m venv omni_env
omni_env\Scripts\pip install onnxruntime-directml numpy pillow
# 权重（40MB）：modelscope.cn/models/AI-ModelScope/OmniParser-v2.0
#   icon_detect/model.pt -> omni_env/models/model.pt
# 导出 ONNX（一次性，需 torch+ultralytics）：
omni_env\Scripts\pip install torch ultralytics onnx
omni_env\Scripts\yolo export model=omni_env\models\model.pt format=onnx imgsz=640 opset=13
```

注意：venv 里先装 `ultralytics` 会顺带装 CPU 版 `onnxruntime` 占位，导出后
必须 `pip install --force-reinstall --no-deps onnxruntime-directml` 扳回来
（两个包共享模块名，后装者生效）。路径可用环境变量 `HUMANOPS_OMNI_PYTHON`
/ `HUMANOPS_OMNI_WORKER` 覆盖。角色边界：OmniParser 不会读文字，在
`locate()` 中只做"命中确认"（UIA/OCR 命中落在其元素框内则提升置信度），
永远不会凭空替文字匹配作主；图标按钮走 `locate_all()`。

### 描述器（Florence-2，严格可选）

给图标按钮生成文字描述，让**纯图标控件**可以按语义查找——图标检测的
框 + 描述的词，补上"无 UIA、无文字"的最后一块盲区。

```python
loc.locate_all(caption=True)              # 页面枚举时给图标挂描述（缓存复用）
loc.locate("保存", use_omni_caption=True)  # 图标语义查找（重，按需开启）
omni.caption(img, targets)                # 或直接调用
```

部署（在 omni_env 里，Python 3.12 必须——torch-directml 无 3.13 轮子）：

```bash
omni_env\Scripts\pip install "transformers==4.46.3" einops timm torch-directml
omni_env\Scripts\pip install --force-reinstall --no-deps onnxruntime-directml
# 权重（1.08GB）：modelscope AI-ModelScope/OmniParser-v2.0 icon_caption/*
#   -> omni_env/models/icon_caption_florence/（processor 文件取自
#      AI-ModelScope/Florence-2-base：preprocessor/tokenizer/自定义代码）
```

实测（RX 5700 XT, DML）：模型加载 ~30s（懒加载，只开 caption 才发生），
描述 ~3.3s/图标（自回归解码逐 token 开销），描述结果按元素位置缓存
（静态界面零重复成本）；DML 中途失败自动永久落 CPU，正确性不受影响。
worker 强制离线模式（HF_HUB_OFFLINE），config 的 auto_map 已 vendor 化。
默认关闭：不开 caption 时 worker 启动照旧 ~2s、不占额外内存。

### 优化机制
- **瓦片差分缓存**（`vision.CachedOCR`）：轮询时只重识别变化的瓦片簇，
  静止区域复用结果——`locate_until` 从秒级降到百毫秒级；
- **命中自证**：UIA 命中先经小裁剪 OCR 复核再返回，anchor 落点同样自证；
- **模糊匹配**：OCR 误读（登录→登隶、NewButton→NewButtor）不致失手；
- **自适应时限**：UIA 遍历预算按窗口树大小自动伸缩（3~12s）；
- **浏览器提示**：浏览器窗口 UIA 无结果时一次性提示
  `--force-renderer-accessibility`；
- **遥测**：`Locator.stats`（属性 dict）记录各引擎命中/失手/耗时，用真实流程数据
  决定引擎优先级；
- **混合 DPI 自检**：`vision.monitor_scales()` 列出各屏缩放，不一致时
  跨屏定位需警惕。

找不到目标时接 `human_find` 扫视搜索，目标未出现时接 `human_wait_for`
耐心曲线——定位层与动作层在这两处咬合。

安全约束：截图按窗口/区域裁剪；OCR 全本地（RapidOCR，默认不外发任何数据）；
除显式调用 `debug_png()` 外不写任何文件。OCR 引擎可插拔
（`vision.set_ocr_engine`），如需处理检测式搞不定的复杂版面，可接入
PaddleOCR-VL-1.6（0.9B，OmniDocBench 96.34，2GB 显存）等本机大模型。

## 安装


```bash
pip install pyautogui        # 真实运行（动作层）需要
pip install uiautomation     # 可选：定位层 UIA 引擎用
pip install rapidocr  # 可选：定位层 OCR 引擎用（本机推理；旧包名
                      # rapidocr-onnxruntime 同样支持，自动识别）
pip install rapidfuzz        # 可选：OCR 模糊匹配用
pip install pypinyin         # 可选：hanzi_to_pinyin() 用
pip install pynput           # 可选：calibrate 录制用
pip install matplotlib       # 可选：visualize 轨迹质检用
```

GPU 加速说明：OCR 默认 CPU 推理（已足够，差分缓存消除了轮询成本）。
如需进一步提速，可在干净 venv 里尝试 `onnxruntime-directml`（A 卡/核显）
或 `onnxruntime-gpu`（N 卡）——注意与现有 onnxruntime 包互斥，直接覆盖
安装可能因运行中进程锁 DLL 而失败。

## Persona：一个一致的人，而不是每步随机

独立随机抽样会让每个动作像不同的人干的。`Persona` 让全部原子共享同一个
"性格"：

```python
import humanops

me = humanops.Persona(tempo=0.85, precision=1.2, typo_prone=0.8)
humanops.set_persona(me)      # 之后所有原子统一变快、更稳、更少出错
humanops.reset_persona()      # 恢复"平均人"
```

- `tempo`：时长倍率（0.8 利落 / 1.0 平均 / 1.4 慢）
- `precision`：稳定性（高 = 震颤少、冲过头少、瞄准准）
- `typo_prone`：打字错误率倍率

用 `calibrate.suggest_persona()` 从真人录像拟合，而不是手调——见下。

## 动作原子

| 函数 | 位置 | 拟人化细节 |
|---|---|---|
| `human_move_to(x, y, width=)` | mouse | 反应时停顿；贝塞尔曲线路径；Fitts 定律计时（`width` = 目标尺寸，小目标更慢）；最小急动度速度曲线（快进慢出）；**2/3 幂律转弯减速**；弹道主笔划 + 末段修正子动作；8-12Hz 正弦震颤；冲过头 + 纠正 |
| `human_click(x, y, clicks=, target_size=)` | mouse | 按下-抬起 40~200ms；双/三击间隔 80~160ms；按下前手指微调（nudge 笔划而非瞬移） |
| `human_hover(x, y, dwell=)` | mouse | 对数正态停留时长 |
| `human_drag(start, end)` | mouse | 预备蓄势、抓取确认、更稳更慢、中途视觉再校准、落位微调——全部是笔划，无瞬移 |
| `human_type(text)` | typing | 对数正态键间隔；digraph 差异；词首慢/词中快；**节奏自相关**（越打越顺/越打越糟的连击段）；三种错误 + 35% 延迟发现连退格；疲劳与 persona 抬升错误率；文本保证精确 |
| `human_press_hold(key, seconds)` | typing | 长按连删 + 收尾单击 |
| `human_type_ime(pinyin)` | typing_ime | 拼音缓冲节奏；Esc 清空重打；扫候选列表停顿；**12% 概率选第 2/3 候选词** |
| `hanzi_to_pinyin(text)` | typing_ime | 汉字转拼音（需 pypinyin） |
| `human_hotkey("ctrl", "c")` | hotkeys | 修饰键依次按下、逆序释放；25% 滚奏和弦；释放犹豫 |
| `human_paste(text, target=)` | hotkeys | 剪贴板粘贴；对数正态上下文切换空档 |
| `human_select_word / _paragraph / _range` | select | 双击选词 / 三击选段 / shift 点击或拖动选区 |
| `human_scroll(pixels, direction=)` | scroll | 定向首甩；甩内 12~35ms；惯性递减；对数正态停顿；落点 ±10% 容差；15% 回滚重读；整格量化 ±1 格 |
| `human_wait_for(predicate)` | wait | 耐心曲线轮询；等久了烦躁微动（笔划） |
| `human_find(locate, approx=)` | wait | 眼睛先行：预期区域扫视搜索 |

## 会话层

```python
s = humanops.start_session()   # 疲劳曲线作用于速度与错误率
s.next_start()                 # 下一个自然开始时间（工作时段、避开午休）
s.inter_task_gap()             # 任务间自然间隔
humanops.maybe_distraction()   # 低概率 alt-tab 走神再回来
humanops.end_session()
```

## 校准与质检

```bash
python -m humanops 不适用；直接:
```

```python
from humanops import calibrate, visualize

# 1) 录 30 秒真人操作（打字 + 移动鼠标，正常干活即可）
calibrate.record(30, "me.jsonl")

# 2) 拟合建议 Persona 并启用
me = calibrate.suggest_persona("me.jsonl")
print(me)                        # Persona(tempo=..., precision=..., typo_prone=...)
humanops.set_persona(me)

# 3) 质检任意一段动作的轨迹
visualize.start_trace()
humanops.human_move_to(600, 400)
visualize.plot_trace("trace.png")
```

`trace.png` 三联图：位置-时间（红线为点击）、速度-时间、XY 路径。
质检要点：速度峰应为钟形而非锯齿；空闲段应断线；无瞬移尖峰；
峰值速度通常在几百到 ~3000 px/s。

## 实战踩坑记录（多显示器 + Chrome）

- **PIL 多显示器截图**：`ImageGrab.grab(bbox=...)` 在副屏/负坐标下会返回
  错位条纹。`vision.screenshot` 已改为整虚拟屏抓取后自行裁剪（含虚拟屏
  原点换算），不要绕过它直接用 PIL。
- **pyautogui Windows 滚轮 bug**：`pyautogui.scroll(clicks)` 把 `clicks`
  原样作为 `mouse_event` 的 dwData 滚轮增量发送，**没有乘 WHEEL_DELTA(120)**，
  实测每次调用只滚 ~0.8px（Chrome，100% 缩放）。`_backend.scroll` 已在
  漏斗里统一乘回 120，实测单格 ~100px、`human_scroll(400)` 实滚 400~500px。
  若绕过 `_backend` 直接调 pyautogui 滚轮，会复现"只动一点"。
- **滚轮落点决定成败**：Chrome 把滚轮事件派给光标下的元素。弹窗类页面
  （如小红书详情模态）光标落在弹窗外/左侧媒体上时页面不动；要滚评论区
  就把鼠标放在评论正文上。拟人化移动后可用 OCR 找一行正文作为落点。
- **OCR 换行拆词**：卡片标题被拆成两行时（"…禅意庭"/"院"）整词 locate
  失败，query 用短关键词。
- **UIA 桌面枚举会无限阻塞**：`GetRootControl().GetChildren()` 在存在
  挂死或不响应 UIA 的顶层窗口（游戏覆盖层、Magpie 之类 GPU hook 工具）
  的机器上永远不返回（实测踩过）。uia_bridge 的窗口匹配与桌面枚举一律走
  `EnumWindows + IsHungAppWindow + ControlFromHandle`，树遍历另有墙钟
  预算兜底——定位层不会因一个不响应的窗口整体卡死。
- **rapidocr 空帧返回**：新版 rapidocr 在检不出文字时返回
  `RapidOCROutput(boxes=None)`（不是 None）——判别引擎输出形状时别拿
  "boxes 是否为 None" 当新版/旧版判据，按 tuple 结构判 legacy。
- **窗口查找 ≠ 内容查找**：`Locator._capture_region` 曾把 `window_title`
  交给 `uia_bridge.find()` 当内容查询——那是去整个桌面找"名字含标题的
  控件"，3s 预算常在轮到正确窗口前耗尽。窗口匹配必须走
  `uia_bridge.find_window()`（EnumWindows + 标题子串，0.1s）；`find()`
  带 window_title 时是"窗口内内容查询"，不得匹配窗口根节点自身——
  其 Name=窗口标题（Chrome 文档容器 pane 的 Name=页面标题，同理），
  查询词撞进标题就是整窗矩形假命中，下一步真实点击点进窗口中心
  （实测踩过：按 @handle 搜索时命中窗口根，误入同名冒牌号资料页）。
- **窗口内定位失败禁止静默扩全屏**：窗口矩形解析不出来时若降级全屏
  OCR，会"命中"别的应用里的同名词——实测命中自己终端对话里的"搜索"
  两个字，真实点击点进了另一个窗口。`Locator._screen_capture()` 在
  窗口作用域下解析失败一律返回 None，绝不扩大截图范围。
- **substring 匹配认错同名卡**：X 用户列表里 @bcherny 与 @bchernyy
  对查询 "bcherny" 都是"包含"关系、同为满分，OCR 返回顺序定胜负。
  匹配分分三档：等值（剥 @ 后全等）1.0 > substring 0.98 > fuzzy。
  高风险选卡场景再加调用端等值校验。
- **GBK 控制台打不出 ✓**：Windows 中文控制台 stdout 默认 GBK，
  print 一个 ✓ 直接 UnicodeEncodeError——关键流程的日志字符要么
  ASCII，要么入口处 `sys.stdout.reconfigure(encoding="utf-8")`。

## 版面结构还原（layout，应用无关）

OCR 只给平铺文本行；`humanops.layout` 用纯几何把任意网页/桌面软件截图
重建为结构树——没有任何站点特定规则，语义由消费端自己解释。

```python
from humanops import layout

doc = layout.parse("page.png")     # 或 PIL Image
layout.print_tree(doc)             # 人类可读
```

重建管线（全部确定性、零模型、零网络）：

1. **墨水掩码** — 与主导背景色不同、或带色相（浅色卡片）的像素
2. **实色矩形 = region** — 卡片封面、图片、面板、按钮；**密集文字按
   原始墨水覆盖率滤除**（字形只盖 ~1/3，真表面闭运算前就是实的）
3. **XY 递归切割** — 沿最宽留白带递归二分（强分割优先：栏沟 > 行距）
4. **挂靠** — 悬挂在 region 正下方 ≤30px 的文字并入该区域（封面→标题/作者）
5. **段落** — 叶内按垂直间距 + 水平跨度重叠/对齐合并（跨栏不误合）
6. **表格** — 兄弟行在 ≥3 条左对齐列轨道上以同一节距成行、行内单元格
   垂直锁定、轨道 span 相互咬合 → 重建 `table`（rows×cells），
   资源管理器/GitHub 文件列表实测直接出行；两栏版式只有 2 条轨道，
   不会被误判成表格
7. **条目列表** — 短行占多数、行距均匀的段落拆成 `list`（导航树/目录/
   链接列）；与窄栏换行文本几何不可分时保留段落并打 `itemized` 特征
8. **列表** — 形状一致、节距均匀的 ≥3 个兄弟块（评论流、卡片流、菜单项）
9. **特征** — 每行 `rel_size`（相对字号）、`indent`、`color`、`on_region`；
   "哪个是作者/标题/时间戳"由消费端按这些特征自行判定

节点种类：`region`（children/attached）、`table`（rows/cells）、`list`
（items）、`paragraph`（lines）。任何文本行都在树上有唯一位置——
"图片上的文字"就是 region 内部的行，"UI 文字"是区域外的行，无需猜。

局限：表格列需 ≥3 条（两栏版式按文章处理）；右对齐数字列靠运行均值
锚点吸附；等宽短行目录与窄栏正文几何不可分，只标 `itemized` 不硬拆；
单元格内换行时行粒度按 OCR 行呈现；视频帖只能拿到当前帧。

实测三层：
```bash
python tests/test_layout_usecases.py        # 合成 ground-truth：两栏文档、
                                            # 深色列表、表单、文件表格、目录
python tests/test_layout.py                 # 真实应用截图夹具（小红书）
python tests/layout_gallery.py 任意图.png   # 任意截图打印结构树，人眼审
```
真实用例已覆盖：记事本、资源管理器（桌面软件）、维基百科条目页、GitHub
仓库页（浅色/深色网页），夹具在 `tests/fixtures/`。

## 虚拟输入模式（不占用真实鼠标键盘）

Windows 每个会话只有一个光标，SendInput 级注入（human_* 原子）必然抢占
它。`virtual` 是与真实输入漏斗并列的第二通道：全程不碰物理鼠标键盘，
自动化运行时人可以继续用机器。

```python
from humanops import locate, vclick, vtype, vscroll

t = locate("保存")                # 定位层照常工作
print(vclick(t))                  # -> "uia:invoke"（语义模式触发）
print(vtype(t, "hello"))          # -> "uia:value"（整值写入，免 IME）
print(vscroll(t, -3))             # -> "msg:wheel"（向目标窗口投递滚轮）
```

双后端自动降级，返回值就是实际走的通道：

| 后端 | 机制 | 适用 |
|---|---|---|
| `uia:invoke/toggle/select/expand/legacy` | UIA 模式 | 多数原生应用；浏览器需 `--force-renderer-accessibility` |
| `uia:value` | ValuePattern 整值写入 | 输入框（免 IME、逐字节精确） |
| `msg:click/char/wheel` | PostMessage 合成消息 | 经典 Win32 控件（EDIT/列表/树） |

- 目标窗口可以**被遮挡、未激活**：控件解析先试 ControlFromPoint，
  未命中再用 EnumWindows 找覆盖该点的可见顶层窗口、按矩形匹配走子树。
  不要走桌面根枚举——任一挂死窗口会让 `GetRootControl().GetChildren()`
  无限阻塞（实测踩过）。
- 悬停态、拖拽、读取 RAWINPUT 的程序（游戏）在虚拟模式下不可用。
- 没有拟人化：虚拟通道不走真实硬件输入层，轨迹/节奏/手误都不适用；
  它的价值是并发与免打扰，不是"像人"。
- 合规边界：UIA 与投递消息在系统层面就是合成输入——这条通道的意义
  是人机共用桌面（无障碍 API 的本职），不是隐身；本库不提供借此对抗
  平台风控的任何手段。
- 要 100% 兼容的虚拟环境：把自动化整个放进 Windows 沙盒 / 虚拟机 /
  第二台机器跑，宿主输入天然不受影响，代码零改动。

## 验证

```bash
python tests/test_typing_correctness.py   # 180 组试验：任何错误路径下文本逐字节精确
python tests/test_persona.py              # tempo/typo_prone 确实改变行为且方向正确
python demo.py                            # 干跑演练全部原子
python demo.py --trace                    # 演练并生成 trace.png
python demo.py --live                     # 真实运行（左上角甩鼠标急停）
```

## 安全与合规

- pyautogui 左上角 FAILSAFE 保留：真实运行时鼠标甩到屏幕左上角立即中止。
- 所有拟人化参数都是函数参数或 Persona 属性，按场景调整。
- 使用前提：操作自己/已授权的账号，遵守目标平台服务条款；本库不提供对抗
  第三方平台风控/设备指纹检测的手段。
