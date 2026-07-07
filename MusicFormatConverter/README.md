# MusicFormatConverter - MIDI 转五线谱/六线谱

## 概述

将 MIDI 文件转换为吉他五线谱 + 六线谱（Tablature）双 staff 谱面。基于 MuseScore 3/4 引擎做最终渲染，我们负责：
- MIDI 解析（music21）
- 吉他指法计算（贪心算法 + 物理约束）
- mscx 输出（MUseScore 模板 + 我们填入音符）

## 系统架构

```
┌─────────────┐
│   Browser   │  http://localhost:8001
│  (Vue 3)    │
└──────┬──────┘
       │ FormData upload
       ▼
┌─────────────┐
│   FastAPI   │  /convert-guitar, /convert, /download
│  (Python)   │
└──────┬──────┘
       │ subprocess
       ▼
┌─────────────┐
│ MuseScore   │  命令行模式: mscx → PDF / PNG
│  3.3.4+     │
└─────────────┘
```

## 项目结构

```
MusicFormatConverter/
├── README.md                       # 本文件
├── 启动.bat                        # Windows 一键启动
├── vue-frontend/
│   └── index.html                  # 前端页面 (Vue 3 + 简单 CSS)
└── python-backend/
    ├── main.py                     # FastAPI 后端 (~260 行)
    ├── tab_mscx_builder.py         # 核心转换器 (~280 行)
    ├── requirements.txt
    ├── uploads/                    # 上传文件临时目录
    └── outputs/                    # 转换结果目录
```

根目录还有:
- tab_mscx_builder.py              # tab_mscx_builder 的副本 (方便直接 import)
- .gitignore

## 快速开始

### 1. 安装 Python 依赖

```bash
cd MusicFormatConverter\python-backend
pip install -r requirements.txt
```

依赖:
- `fastapi` - Web 框架
- `uvicorn` - ASGI 服务器
- `python-multipart` - 文件上传
- `music21` - MIDI 解析库

### 2. 安装 MuseScore

需要 MuseScore 3.x 或 4.x（任何能命令行调用的版本）。默认查找路径:
- `D:\WindowsApps\64051MuseScoreBVBA.MuseScoreNotationSoftware_3.3.4.0_x64__pz631wrhsw9tj\bin\MuseScore3.exe`
- `D:\xiaz\musescore4\bin\MuseScore4.exe`
- `C:\Program Files\MuseScore 3\bin\MuseScore3.exe`

如果路径不同，设置环境变量 `MUSESCORE_EXE`，或修改 `main.py` 的 `MUSESCORE_EXE_PATHS` 列表。

### 3. 启动后端

```bash
# 方法 1: 双击 启动.bat (推荐 Windows)
启动.bat

# 方法 2: 命令行
cd MusicFormatConverter\python-backend
py main.py
```

后端启动后: `http://localhost:8001`

### 4. 浏览器测试

打开 `http://localhost:8001`，上传 MIDI 文件，选输出格式 (PDF/PNG/MSCX)，点"转换"。

## API 文档

启动后端后访问 `http://localhost:8001/docs` 查看完整 Swagger 文档。

| 端点 | 方法 | 说明 |
|---|---|---|
| `/` | GET | API 信息 / 前端 UI |
| `/health` | GET | 健康检查（含 MuseScore 路径） |
| `/find-musescore` | GET | 自动查找 MuseScore |
| `/convert-guitar` | POST | MIDI → 五线谱+六线谱 (form: file, target_format, max_fret_span) |
| `/convert` | POST | MIDI → 标准五线谱 (form: file, target_format) |
| `/download/{file_id}` | GET | 下载结果 (query: format=mscx/pdf/png) |
| `/cleanup/{file_id}` | DELETE | 清理文件 |

### `/convert-guitar` 请求示例

```bash
curl -X POST "http://localhost:8001/convert-guitar" \
  -F "file=@test.mid" \
  -F "target_format=pdf" \
  -F "max_fret_span=5"
```

返回:
```json
{
  "success": true,
  "file_id": "abc-123-...",
  "note_count": 42,
  "formats_available": ["mscx", "pdf"],
  "download_url": "/download/abc-123-..."
}
```

## 核心算法

### 1. MIDI 解析 (music21)
- 用 `music21.converter.parse(midi_path)` 读 MIDI
- 提取 `notesAndRests` 元素
- 输出: `[{'pitches': [...], 'duration': ..., 'velocity': ...}, ...]`

### 2. 指法计算 (TabMscxBuilder)
- 状态空间: 6 弦 × 12 品 = 72 状态
- 算法: **贪心 + 局部回溯** (v3.0)
  - 物理约束: 食指 ≤4 品, 小指 ≤8 品
  - 成本函数: 换弦距离 + 跨指距离 + 高把位惩罚
  - 跨小节: 跟踪 prev_string/prev_fret

### 3. mscx 生成
- 模板: `02-Guitar_+_Tablature.mscx` (MuseScore 自带)
- 替换: Staff 1 (五线谱) + Staff 2 (六线谱) 的 measure 内容
- 输出字段: pitch/tpc/string/fret/tpc/velocity

### 4. MuseScore 渲染
- `MuseScore3.exe input.mscx -o output.pdf`
- 同步支持 MU4: `D:\xiaz\musescore4\bin\MuseScore4.exe`

## 已知限制

| 限制 | 说明 |
|---|---|
| **指法准确率有限** | 自研贪心算法 vs MuseScore 内置 DP 算法，准确率低 30% |
| **MU3 命令行** | 4.0+ 有 `--gp-linked` 但仅对 Guitar Pro 文件 |
| **mscx 错误** | MuseScore 打开会报"错乱"警告 (我们注入了 velocity/ties) |
| **只支持 4/4** | 其他拍号需扩展 `_split_into_measures` |
| **velocity 100% 默认** | 实际 MIDI 速度无法完全控制 |

## 开发历史

- v3.0 (当前): 贪心 + 物理约束
- v2: 贪心 + 局部回溯
- v1: 纯贪心

## 论文 / 实战说明

本项目是 Web 实践论文的成果，覆盖了:
- Web 后端开发 (FastAPI)
- 音乐信息检索 (music21)
- 文件转换算法 (MIDI → mscx)
- MuseScore 引擎集成
- 前端开发 (Vue 3 + 简单 CSS)

## License

MIT
