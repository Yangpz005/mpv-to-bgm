-- mpv-to-bgm main.lua — 播放同步插件
-- ============================================================
-- 安装: 将整个 mpv-to-bgm 文件夹复制到 mpv scripts 目录
-- 配置: script-opts/mpv-to-bgm.conf
-- ============================================================

local opts = require("mp.options")

local options = {
    threshold = 0.9,     -- 播放进度阈值（0-1）
    python_cmd = "",     -- Python 命令（留空自动检测）
}
opts.read_options(options, "mpv-to-bgm")

local script_dir = mp.get_script_directory()
local sync_script = script_dir .. "/src/main.py"
local config_file = script_dir .. "/config.json"

-- 自动检测 Python 命令
local function detect_python()
    if options.python_cmd ~= "" then
        return options.python_cmd
    end
    local platform = mp.get_property("platform", "") or ""
    if platform:find("win") then
        return "python"
    end
    return "python3"
end

local PYTHON_CMD = detect_python()

------------------------------------------------------------------------
-- 日志
------------------------------------------------------------------------

local function log(msg)
    mp.msg.info("[mpv-to-bgm] " .. msg)
end

local function warn(msg)
    mp.msg.warn("[mpv-to-bgm] " .. msg)
end

------------------------------------------------------------------------
-- 状态
------------------------------------------------------------------------

local synced = false        -- 当前文件是否已同步
local last_position = 0     -- 最后一次播放位置（缓存，避免 end-file 时取不到）
local current_duration = 0  -- 当前文件总时长

------------------------------------------------------------------------
-- 调用 Python 同步脚本
------------------------------------------------------------------------

local function run_sync(file_path)
    local args = { PYTHON_CMD, sync_script, "--file-path", file_path, "--config", config_file }

    if current_duration > 0 then
        table.insert(args, "--duration")
        table.insert(args, tostring(current_duration))
    end

    if last_position > 0 then
        table.insert(args, "--position")
        table.insert(args, tostring(last_position))
    end

    log("Running: " .. table.concat(args, " "))

    -- detach=false 确保子进程真正启动
    mp.command_native_async(
        { name = "subprocess", args = args, detach = false },
        function(_, result, error)
            if error then
                warn("Subprocess error: " .. tostring(error))
            elseif result and type(result) == "table" and result.status ~= 0 then
                warn("Python exited with code: " .. tostring(result.status))
            else
                log("Python sync completed.")
            end
        end
    )
end

------------------------------------------------------------------------
-- 事件驱动
------------------------------------------------------------------------

-- 新文件加载时重置状态
mp.register_event("file-loaded", function()
    synced = false
    last_position = 0
    current_duration = 0
    log("New file loaded, state reset.")
end)

-- 实时缓存播放位置
mp.observe_property("time-pos", "number", function(_, value)
    if value and value > 0 then
        last_position = value
    end
end)

-- 实时缓存总时长
mp.observe_property("duration", "number", function(_, value)
    if value and value > 0 then
        current_duration = value
    end
end)

-- 播放进度达到阈值时立即同步
mp.observe_property("percent-pos", "number", function(_, percent)
    if synced then
        return
    end

    if not percent then
        return
    end

    local threshold_pct = options.threshold * 100
    if percent >= threshold_pct then
        local path = mp.get_property_native("path")
        if path and path ~= "" then
            synced = true
            log(string.format("Progress %.1f%% >= %.0f%%, triggering sync.", percent, threshold_pct))
            run_sync(path)
        end
    end
end)

-- 自然播放结束（eof）时同步（兜底，如果进度观察没触发）
mp.register_event("end-file", function(event)
    local reason = event and event.reason or "unknown"
    log("end-file: reason=" .. tostring(reason))

    if synced then
        log("Already synced, skipping.")
        return
    end

    -- 自然播完 = 一定看完了
    if reason == "eof" then
        local path = mp.get_property_native("path")
        if path and path ~= "" then
            synced = true
            log("EOF reached, triggering sync.")
            run_sync(path)
        end
    end
end)

-- 脚本启动日志
log("Script loaded! dir=" .. script_dir)
log("sync_script=" .. sync_script)
log("config_file=" .. config_file)
log("python_cmd=" .. PYTHON_CMD)
log("threshold=" .. tostring(options.threshold))
