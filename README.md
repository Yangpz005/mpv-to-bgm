# mpv-to-bgm

将 mpv 播放记录自动同步到 Bangumi（bgm.tv）的追番工具。播放进度超过 90% 时自动标记对应集数为"看过"。

## 功能特性

- **自动同步**：播放进度达到 90% 即时触发，无需等播放结束
- **多级匹配**：手动映射 → 别名 → 缓存 → Bangumi 搜索 → AniList 搜索
- **模糊搜索**：支持标题相似度匹配（≥90% 自动，70-90% 警告）
- **智能解析**：支持 S01E01、[01]、- 01、第12话 等多种文件名格式
- **别名映射**：罗马音/英文标题自动转换为日文名搜索
- **手动映射**：通过 JSON 文件或 CLI 命令绑定标题到 Bangumi 条目
- **本地缓存**：SQLite 存储，自动学习，越用越快
- **去重机制**：避免重复标记同一集
- **日志轮转**：自动管理日志文件大小
- **API 代理**：支持自定义 API 镜像/反代地址
- **Token 自动刷新**：access_token 过期后自动续期

## 环境要求

- Python 3.9+
- mpv 0.33.0+（支持 Lua 脚本）
- `requests` 库

## 安装

### 1. 安装 Python 依赖

```bash
pip install requests
```

### 3. 创建配置文件
把`config.example.json`改名成`config.json`

```bash
cp config.example.json config.json
```

然后编辑 `config.json`，按需修改 `api_base_url`、`threshold`、`log_file` 等字段。
`access_token` 和 `refresh_token` 不需要手动填，下一步授权会自动写入。

### 4. 首次授权

运行授权工具，自动打开浏览器完成 Bangumi OAuth 登录：

```bash
python src/authorize.py
```

授权成功后 `access_token` 和 `refresh_token` 会自动写入 `config.json`。

也可使用手动模式：

```bash
python src/authorize.py --manual
```

### 5. 安装 mpv 插件

将整个 `mpv-to-bgm` 文件夹复制到 mpv 的 scripts 目录：

**MPV_lazy:**

```
portable_config/scripts/mpv-to-bgm/
├── main.lua
├── config.json
├── aliases.json
├── manual_mapping.json
└── src/
```

**标准 mpv:**

```
%APPDATA%/mpv/scripts/mpv-to-bgm/
```

如需自定义阈值，在 `script-opts/` 下创建 `mpv-to-bgm.conf`：

```
threshold=0.9
python_cmd=C:\Python312\python.exe
```

## 配置说明

### config.json

```json
{
    "bangumi": {
        "access_token": "your_token",
        "refresh_token": "your_refresh_token",
        "api_base_url": ""
    },
    "sync": {
        "threshold": 0.9,
        "ignore_keywords": ["NCED", "NCOP", "PV", "Menu", "总集篇", "SP"]
    },
    "cache": {
        "db_path": ""
    },
    "log_level": "INFO",
    "log_file": ""
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `access_token` | string | Bangumi API 令牌，通过 `authorize.py` 自动获取 |
| `refresh_token` | string | 刷新令牌，过期后自动刷新 |
| `api_base_url` | string | API 地址，留空使用官方地址，可填镜像反代 |
| `threshold` | float | 播放进度阈值（0-1），达到后触发同步 |
| `ignore_keywords` | string[] | 文件名含这些关键词时跳过（不区分大小写） |
| `db_path` | string | 缓存数据库路径，留空默认 APPDATA，支持相对路径 |
| `log_level` | string | 日志级别：DEBUG / INFO / WARNING / ERROR |
| `log_file` | string | 日志文件路径，留空只输出到终端，支持相对路径 |

### aliases.json — 标题别名映射

将罗马音/英文标题映射为日文/中文官方名，提高搜索命中率：

```json
{
    "Toradora!": "とらドラ！",
    "Frieren": "葬送のフリーレン",
    "Mushoku Tensei": "無職転生"
}
```

### manual_mapping.json — 手动绑定

当自动搜索失败或不准确时，直接绑定标题到 Bangumi subject_id：

```json
{
    "Toradora!": { "1": 1678 },
    "Grow Up Show": { "1": 570583 }
}
```

格式：`"标题": { "季数": subject_id }`

## 匹配管道

当播放一个视频时，按以下优先级查找 Bangumi 条目：

```
文件名 → 解析标题
    │
    ├─ ① 手动映射（manual_mapping.json，最高优先级）
    ├─ ② 别名映射（aliases.json → Bangumi 搜索）
    ├─ ③ 本地缓存（SQLite，自动学习）
    ├─ ④ Bangumi API 搜索（含模糊匹配）
    └─ ⑤ AniList 搜索（罗马音 → 日文名 → Bangumi）
```

## CLI 命令

```bash
# 手动绑定标题到 Bangumi subject_id
python src/main.py --map "Toradora!" 1678

# 查看所有映射
python src/main.py --list-maps

# 删除手动映射
python src/main.py --unmap "Toradora!"

# 预览模式（只解析和搜索，不标记）
python src/main.py --file-path "video.mkv" --dry-run

# 正常同步
python src/main.py --file-path "video.mkv" --config config.json
```

## 文件结构

```
mpv-to-bgm/
├── main.lua                    ← mpv 插件入口
├── config.json                 ← 配置文件
├── aliases.json                ← 标题别名映射
├── manual_mapping.json         ← 手动绑定
├── src/
│   ├── main.py                 ← Python 入口 + CLI 命令
│   ├── parser.py               ← 文件名解析（标题、集数、季数）
│   ├── bgm_client.py           ← Bangumi API 客户端（搜索、章节、标记）
│   ├── anilist_client.py       ← AniList API 客户端（罗马音转换）
│   ├── mapper.py               ← 多级匹配管道 + SQLite 缓存
│   ├── config.py               ← 配置加载
│   └── authorize.py            ← OAuth 授权工具
├── tests/                      ← 单元测试 + 集成测试（155 个用例）
├── script-opts/
│   └── mpv-to-bgm.conf         ← mpv 插件配置
├── TODO.md                     ← 待解决问题
└── README.md
```

## 已知限制

- 部分非标准命名格式可能匹配失败，可通过 `manual_mapping.json` 手动绑定
- 不支持集数偏移（如绝对集数 vs 每季重新计数）
- AniList 搜索需要网络可访问 `graphql.anilist.co`

## 许可证

MIT License
