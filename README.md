# NIKKE 立绘壁纸工坊（nikke-dynamic-wallpaper）

《胜利女神：妮姬》（GODDESS OF VICTORY: NIKKE）立绘下载与 Wallpaper Engine 动态壁纸工具。从静态 Spine 资产库按需获取角色立绘，在本地图鉴中切换姿势与背景并预览互动，导出为 Wallpaper Engine 网页壁纸。

## 基本功能

- **图鉴管理**：随库提供 237 位可玩妮姬及 400+ 皮肤的中文元数据、头像与拼音检索索引，剔除杂兵与剧情 NPC，支持一键在线刷新最新列表。
- **双运行时与三姿势**：按 `.skel` 文件头自动匹配 Spine 4.0 / 4.1 运行时，支持大厅（idle）、瞄准（aim）、掩体（cover）三种官方姿势实时切换。
- **背景与扩图超分**：支持本地场景图库分类、智能场景推荐、外部扩图导入，并内置 Waifu2x / Real-CUGAN / Real-ESRGAN 本地 GPU 超分放大。
- **互动预览与调校**：支持点击触发大动作与多种情绪表情轮询，提供画面 / 人物 / 背景三模式缩放与拖拽构图。
- **壁纸导出**：一键生成并应用 Wallpaper Engine 工程，保留点击互动开关、缩放、偏移与对齐等原生属性。

## 快速开始

### 环境要求

- Windows 10 / 11（需要 WebView2 运行时，Win11 通常自带）
- Python 3.10+
- Node.js 18+

### 启动（源码版）

```bat
:: 1. 安装 Python 依赖
pip install -r requirements.txt

:: 2. 安装前端依赖（start.bat 也会在缺失时自动执行）
cd frontend && npm install && cd ..

:: 3. 一键启动（默认后端 8864 / 前端 5182 / 桌面窗口）
start.bat
```

- 关闭应用窗口后启动器会自动清理后端与 Vite 进程。
- 打包桌面版可执行 `python scripts/build_pack.py`（产物位于 `dist/nikke-dynamic-wallpaper/`，内置后端 8874 / 静态前端 5192）。

## 第三方开源代码与协议

### 参考项目与集成工具

| 项目 / 工具 | 用途 | 开源协议 |
|---|---|---|
| [nikke-db](https://github.com/nikke-db)（`nikke-db-legacy.pages.dev`） | 角色/皮肤 Spine 资产与元数据数据源 | 以对应上游仓库为准 |
| [nihui/realcugan-ncnn-vulkan](https://github.com/nihui/realcugan-ncnn-vulkan) | 本地 Real-CUGAN Vulkan 超分引擎 | MIT |
| [nihui/waifu2x-ncnn-vulkan](https://github.com/nihui/waifu2x-ncnn-vulkan) | 本地 Waifu2x Vulkan 超分引擎 | MIT |
| [xinntao/Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN) | 本地 Real-ESRGAN 超分引擎与模型 | BSD-3-Clause |
| [EsotericSoftware/spine-runtimes](https://github.com/EsotericSoftware/spine-runtimes) | Spine 4.0 / 4.1 WebGL 渲染运行时（`spine-webgl`） | Spine Runtimes License Agreement |

### 核心依赖库

- **Python**：`pywebview`（BSD-3-Clause）、`Pillow`（MIT-CMU）、`requests`（Apache-2.0）、`pypinyin`（MIT）
- **前端**：`Vue` / `Vue Router` / `Naive UI`（MIT）

## 免责声明

- 本工具仅作为个人学习、桌面预览与 Wallpaper Engine 壁纸制作用途，仓库不内置、不传播任何游戏版权素材。
- 《胜利女神：妮姬》相关立绘、骨骼、场景与版权均归 SHIFT UP 及发行商 Level Infinite 所有，请遵守相关服务条款，勿用于商业用途。
