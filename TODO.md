# mpv-to-bgm 待解决问题

## 高优先级

### 1. 标题别名匹配
- **问题**: 罗马音/英文名（如 Toradora!）在 Bangumi 搜索失败，Bangumi 用日文/中文名
- **方案**: 添加本地别名映射表，支持 `aliases.json` 手动配置；或接入翻译 API fallback
- **示例**: `{"Toradora!": "龙与虎", "LV999 no Murabito": "LV999的村民"}`

### 2. 手动映射命令行工具
- **问题**: 搜索失败时用户无法手动绑定 title → subject_id
- **方案**: 提供 CLI 命令，如 `python src/main.py --map "Toradora!" 12345`
- **备注**: `Mapper.set_manual_mapping()` 方法已实现，只需加 CLI 入口

### 3. dry-run 模式 ✅ 已完成
- **方案**: `--dry-run` 参数，执行解析和搜索但不标记看过

## 中优先级

### 4. Lua 端去重优化
- **问题**: Python 端有去重但 Lua 端每次仍启动 Python 进程，浪费资源
- **方案**: 在 Lua 端维护一个已同步文件路径的 JSON 记录，命中则跳过 Python 调用

### 5. 日志文件轮转 ✅ 已完成
- **方案**: `RotatingFileHandler`，单文件 1MB，保留 3 个备份

### 6. episode 偏移支持
- **问题**: 某些压制组用绝对集数（如第 49 集），Bangumi 按季分（第 5 季第 1 集）
- **方案**: 在 config 或手动映射中支持 `episode_offset` 字段

## 低优先级

### 7. 配置校验
- **问题**: `threshold` 填 2.0 不报错，`log_level` 填错无提示
- **方案**: 加载配置后校验字段类型和范围

### 8. 播放列表批量优化
- **问题**: 连播 10 集时启动 10 个独立 Python 进程
- **方案**: 考虑常驻进程模式或批量提交

### 9. 端到端集成测试 ✅ 已完成
- **方案**: `tests/test_integration.py`，8 个测试覆盖完整流水线
- **覆盖场景**: 正常同步、进度不足跳过、关键词过滤、去重、搜索失败、标记失败、多种文件名格式
