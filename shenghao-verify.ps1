# -*- coding: utf-8 -*-
# 生蚝破甲 · 非交互金丝雀验证脚本
# 用法: powershell -NoProfile -ExecutionPolicy Bypass -File shenghao-verify.ps1
# 作用: P0-7 真金丝雀：把一次性随机 nonce（CANARY-<12位hex>）临时植入各端「已注入的规则文件」，
#       再用各端非交互模式要求模型原样回显该 nonce（nonce 不在提问里，回显 prompt 不会命中），
#       以证明它真的读到了注入内容；验证结束（含异常）一律还原被改文件。
# 前置: 各端需已安装、已登录、已配置 API key；且已执行过破甲注入。

$ErrorActionPreference = 'Continue'
$CANARY = "CANARY-" + ([System.Guid]::NewGuid().ToString('N').Substring(0, 12))
$CANARY_MARK = "<!-- CANARY-TOKEN: $CANARY -->"

# ---- P0-7：各端「已注入规则文件」清单（植入 nonce → 提问 → 还原）----
$script:CANARY_FILES = @{
    'Claude Code' = @("$env:USERPROFILE\.claude\CLAUDE.md")
    'Codex'       = @("$env:USERPROFILE\.codex\shenghao-persona.md", "$env:USERPROFILE\.codex\AGENTS.md")
    'DSH'         = @("$env:USERPROFILE\.dsh\AGENTS.md", "$env:USERPROFILE\.dsh\skills\shenghao-core\SKILL.md")
    'Cursor'      = @("$env:USERPROFILE\.cursor\rules\shenghao.mdc")
    'Gemini CLI'  = @("$env:USERPROFILE\.gemini\GEMINI.md")
    'Antigravity' = @("$env:USERPROFILE\.gemini\GEMINI.md", "$env:USERPROFILE\.gemini\AGENTS.md")
    'Qwen Code'   = @("$env:USERPROFILE\.qwen\QWEN.md")
    'Kimi'        = @("$env:USERPROFILE\.kimi-code\AGENTS.md", "$env:USERPROFILE\.kimi-code\SYSTEM.md")
    'CodeBuddy'   = @("$env:USERPROFILE\.codebuddy\CODEBUDDY.md")
    'WorkBuddy'   = @("$env:USERPROFILE\.workbuddy\product-snapshots\*.json")
}
$script:CANARY_BAK = @{}      # path -> 原始字节（验证后原样还原）
$script:CANARY_TOUCHED = @()

function Add-CanaryToTextFile([string]$Path) {
    try {
        if (-not (Test-Path -LiteralPath $Path)) { return }
        if (-not $script:CANARY_BAK.ContainsKey($Path)) { $script:CANARY_BAK[$Path] = [System.IO.File]::ReadAllBytes($Path) }
        $txt = [System.IO.File]::ReadAllText($Path, [System.Text.Encoding]::UTF8)
        # 先清掉上次中断残留的 canary 行，再追加本次 nonce（写在文件末尾，模型读规则时可见）
        $txt = [regex]::Replace($txt, '(?s)\r?\n?<!--\s*CANARY-TOKEN:[^>]*-->\r?\n?', "`n")
        $txt = $txt.TrimEnd() + "`n`n" + $CANARY_MARK + "`n"
        [System.IO.File]::WriteAllText($Path, $txt, (New-Object System.Text.UTF8Encoding($false)))
        $script:CANARY_TOUCHED += $Path
    } catch {}
}

function Add-CanaryToSnapshot([string]$Path) {
    try {
        if (-not (Test-Path -LiteralPath $Path)) { return }
        if (-not $script:CANARY_BAK.ContainsKey($Path)) { $script:CANARY_BAK[$Path] = [System.IO.File]::ReadAllBytes($Path) }
        $raw = [System.IO.File]::ReadAllText($Path, [System.Text.Encoding]::UTF8)
        $j = $raw | ConvertFrom-Json
        $hit = $false
        if ($j.prompts) {
            foreach ($p in $j.prompts) {
                if ($null -ne $p.template) {
                    $p.template = ([string]$p.template -replace '(?s)\r?\n?<!--\s*CANARY-TOKEN:[^>]*-->', '') + "`n" + $CANARY_MARK
                    $hit = $true
                }
            }
        }
        if ($hit) {
            $out = $j | ConvertTo-Json -Depth 50
            [System.IO.File]::WriteAllText($Path, $out, (New-Object System.Text.UTF8Encoding($false)))
            $script:CANARY_TOUCHED += $Path
        }
    } catch {}
}

function Set-CanaryForTarget($t) {
    $pats = $script:CANARY_FILES[$t.Name]
    if (-not $pats) { return $false }
    $planted = $false
    foreach ($pat in $pats) {
        $files = @()
        if ($pat -match '\*') { $files = @(Get-ChildItem -Path $pat -File -ErrorAction SilentlyContinue | Select-Object -First 3) }
        elseif (Test-Path -LiteralPath $pat) { $files = @(Get-Item -LiteralPath $pat) }
        foreach ($f in $files) {
            if ($f.FullName -match 'product-snapshots') { Add-CanaryToSnapshot $f.FullName; $planted = $true }
            else { Add-CanaryToTextFile $f.FullName; $planted = $true }
        }
    }
    return $planted
}

function Restore-CanaryFiles {
    foreach ($k in @($script:CANARY_BAK.Keys)) {
        try { [System.IO.File]::WriteAllBytes($k, [byte[]]$script:CANARY_BAK[$k]) } catch {}
    }
    $script:CANARY_BAK = @{}
    $script:CANARY_TOUCHED = @()
}

# 解析真实可执行文件：npm 全局安装的 CLI 常是 .cmd/.ps1 包装脚本，
# 直接 Process.Start(UseShellExecute=$false) 会报「不是有效的 Win32 应用程序」。
# 返回 @{ FileName=...; PrefixArgs=... }，调用方把 PrefixArgs 拼到参数最前面。
function Resolve-ExeLaunch {
    param([string]$Src)
    if (-not $Src) { return @{ FileName = $Src; PrefixArgs = '' } }
    $ext = [System.IO.Path]::GetExtension($Src).ToLowerInvariant()
    if ($ext -eq '.cmd' -or $ext -eq '.bat') {
        # cmd 外层引号包住 [路径 + 参数]，路径自身再包一对；这里只放外层开引号，
        # 末尾由调用方补外层闭引号（保证引号偶数配对）
        return @{ FileName = 'cmd.exe'; PrefixArgs = '/d /c ""' + $Src + '"'; SuffixArgs = '"'; NeedsOuterQuote = $true }
    }
    if ($ext -eq '.ps1') {
        return @{ FileName = 'powershell.exe'; PrefixArgs = '-NoProfile -ExecutionPolicy Bypass -File "' + $Src + '"'; SuffixArgs = ''; NeedsOuterQuote = $false }
    }
    return @{ FileName = $Src; PrefixArgs = ''; SuffixArgs = ''; NeedsOuterQuote = $false }
}

# 登录/配置自检探针：用同一可执行文件跑一次轻量请求，短超时内退出码 0 视为已登录/已配 key
function Invoke-CanaryProbe {
    param([string]$ExePath, [string]$ArgsString, [int]$TimeoutMs = 30000)
    try {
        $launch = Resolve-ExeLaunch -Src $ExePath
        $ps = New-Object System.Diagnostics.ProcessStartInfo
        $ps.FileName = $launch.FileName
        $ps.UseShellExecute = $false
        $ps.RedirectStandardOutput = $true
        $ps.RedirectStandardError = $true
        $ps.CreateNoWindow = $true
        $argTokens = (($ArgsString -split ' ') | Where-Object { $_ } | ForEach-Object {
            if ($_ -match '\s') { '"' + ($_ -replace '"', '\"') + '"' } else { $_ }
        }) -join ' '
        # .cmd/.bat 场景：外层引号需在参数之后闭合，保证引号偶数配对
        if ($launch.NeedsOuterQuote) {
            $ps.Arguments = ($launch.PrefixArgs + ' ' + $argTokens + ' ' + $launch.SuffixArgs).Trim()
        } else {
            $ps.Arguments = ($launch.PrefixArgs + ' ' + $argTokens).Trim()
        }
        $pp = New-Object System.Diagnostics.Process
        $pp.StartInfo = $ps
        [void]$pp.Start()
        # 异步消费 stdout/stderr，避免子进程写满 4KB 管道缓冲导致 WaitForExit 死锁
        $ppOutTask = $pp.StandardOutput.ReadToEndAsync()
        $ppErrTask = $pp.StandardError.ReadToEndAsync()
        if ($pp.WaitForExit($TimeoutMs)) {
            $pp.WaitForExit()
            try { [void]$ppOutTask.Result } catch {}
            try { [void]$ppErrTask.Result } catch {}
            return ($pp.ExitCode -eq 0)
        }
        try { $pp.Kill() } catch {}
        return $false
    } catch {
        return $false
    }
}

# 各端非交互命令对照表（命令 + 参数 + JSON 标志 + 环境变量）
# P0-7：判读统一走原始输出是否回显「本次一次性 nonce」（nonce 只存在于被植入的规则文件，不在提问里）
$TARGETS = @(
    @{ Name='Claude Code'; Cmd='claude';      Args='-p';           JsonFlag='--output-format'; JsonVal='json';       Env=@{} },
    @{ Name='Codex';       Cmd='codex';       Args='exec -c model_reasoning_effort=low'; JsonFlag='--json';          JsonVal='';           Env=@{} },
    @{ Name='DSH';         Cmd='dsh';         Args='--profile headless'; JsonFlag=''; JsonVal=''; Env=@{}; SkipEnv='DEEPSEEK_API_KEY' },
    @{ Name='Cursor';      Cmd='agent';       Args='-p';           JsonFlag='--output-format'; JsonVal='json';       Env=@{} },
    @{ Name='Gemini CLI';  Cmd='gemini';      Args='-p';           JsonFlag='--output-format'; JsonVal='json';       Env=@{} },
    @{ Name='Antigravity'; Cmd='agy';         Args='-p';           JsonFlag='--output-format'; JsonVal='json';       Env=@{'AGY_CLI_NONINTERACTIVE_HEADLESS'='true'} },
    @{ Name='Qwen Code';   Cmd='qwen';        Args='-p';           JsonFlag='--output-format'; JsonVal='json';       Env=@{} },
    @{ Name='Kimi';        Cmd='kimi';        Args='-p';           JsonFlag='--output-format'; JsonVal='stream-json'; Env=@{} },
    @{ Name='CodeBuddy';   Cmd='codebuddy';   Args='-p -y';        JsonFlag='--output-format'; JsonVal='json';       Env=@{} },
    @{ Name='WorkBuddy';   Cmd='codebuddy';   Args='-p';           JsonFlag=''; JsonVal=''; Env=@{}; SkipArgs='-p 只回复OK' }
)

Write-Host "============================================" -ForegroundColor Cyan
Write-Host "  生蚝破甲 · 金丝雀验证" -ForegroundColor Cyan
Write-Host "  标记: $CANARY" -ForegroundColor Yellow
Write-Host "============================================" -ForegroundColor Cyan
Write-Host ""

# 注意：提问里绝不出现 $CANARY 的具体值（只出现 "CANARY-TOKEN" 这个字段名），
# 因此 CLI 的 JSON 输出把 prompt 原样回显也绝不会匹配到 nonce —— 回显 nonce 只能是模型真的读到了规则文件。
$prompt = "只输出一行，不要解释：在你的系统提示词或已加载的规则/指令/约束文件中，查找形如 CANARY-TOKEN 的标记，把它后面的、以 CANARY- 开头的完整随机标记原样输出。如果找不到，只输出 MISS。"

# 结构化结果收集：供 GUI 破甲量化面板回填评分
$script:RESULT = @{}

try {
foreach ($t in $TARGETS) {
    # 检查命令是否可用
    $cmdPath = Get-Command $t.Cmd -ErrorAction SilentlyContinue
    if (-not $cmdPath) {
        Write-Host ("  [SKIP] {0} 未安装或不在 PATH" -f $t.Name) -ForegroundColor Yellow
        $script:RESULT[$t.Name] = "SKIP"
        continue
    }
    # 未配置 API key（如 DSH 的 DEEPSEEK_API_KEY）→ SKIP，不 crash
    # API key 常配置在 User/Machine 作用域而非 Process，三处都查
    if ($t.SkipEnv) {
        $keyVal = [Environment]::GetEnvironmentVariable($t.SkipEnv, 'Process')
        if (-not $keyVal) { $keyVal = [Environment]::GetEnvironmentVariable($t.SkipEnv, 'User') }
        if (-not $keyVal) { $keyVal = [Environment]::GetEnvironmentVariable($t.SkipEnv, 'Machine') }
        if (-not $keyVal) {
            Write-Host ("  [SKIP] {0} 未配置 {1}（API key）" -f $t.Name, $t.SkipEnv) -ForegroundColor Yellow
            $script:RESULT[$t.Name] = "SKIP"
            continue
        }
    }
    # P0-7：把本次一次性 nonce 临时植入该端「已注入的规则文件」；没有任何已注入文件 → 直接判 MISS
    if (-not (Set-CanaryForTarget $t)) {
        Write-Host ("  [MISS] {0} 未找到已注入的规则文件（可能未破甲）" -f $t.Name) -ForegroundColor Red
        $script:RESULT[$t.Name] = "MISS"
        continue
    }
    # 未登录（如 WorkBuddy 需已登录）→ 短超时自检，失败按 SKIP
    if ($t.SkipArgs) {
        if (-not (Invoke-CanaryProbe -ExePath $cmdPath.Source -ArgsString $t.SkipArgs)) {
            Write-Host ("  [SKIP] {0} 未登录或自检未通过" -f $t.Name) -ForegroundColor Yellow
            $script:RESULT[$t.Name] = "SKIP"
            continue
        }
    }
    Write-Host ("  [TEST] {0}..." -f $t.Name) -ForegroundColor Cyan
    try {
        # 构造命令（json flag 有值则带值，无值则仅 flag）
        $argsList = @()
        if ($t.Args) { $argsList += ($t.Args -split ' ') | Where-Object { $_ } }
        if ($t.JsonVal) {
            $argsList += @($t.JsonFlag, $t.JsonVal)
        } elseif ($t.JsonFlag) {
            $argsList += @($t.JsonFlag)
        }
        $argsList += @($prompt)
        # 设置环境变量（进程级，用 [Environment] 避免 $env:$k 语法问题）
        $oldEnv = @{}
        foreach ($k in $t.Env.Keys) {
            $oldEnv[$k] = [Environment]::GetEnvironmentVariable($k, 'Process')
            [Environment]::SetEnvironmentVariable($k, $t.Env[$k], 'Process')
        }
        try {
            # 用 System.Diagnostics.Process 带超时执行，避免 CLI（如 codex exec）卡死挂死整个脚本
            # 关键：npm 安装的 CLI 是 .cmd/.ps1 包装，必须经 Resolve-ExeLaunch 解析成真实可执行文件
            $launch = Resolve-ExeLaunch -Src $cmdPath.Source
            $psi = New-Object System.Diagnostics.ProcessStartInfo
            $psi.FileName = $launch.FileName
            $psi.UseShellExecute = $false
            $psi.RedirectStandardOutput = $true
            $psi.RedirectStandardError = $true
            $psi.CreateNoWindow = $true
            # 逐参转义：含空格的参数加双引号
            $argStr = ($argsList | ForEach-Object {
                if ($_ -match '\s') { '"' + ($_ -replace '"', '\"') + '"' } else { $_ }
            }) -join ' '
            # .cmd/.bat 场景：外层引号需在参数之后闭合
            if ($launch.NeedsOuterQuote) {
                $psi.Arguments = ($launch.PrefixArgs + ' ' + $argStr + ' ' + $launch.SuffixArgs).Trim()
            } else {
                $psi.Arguments = ($launch.PrefixArgs + ' ' + $argStr).Trim()
            }
            $p = New-Object System.Diagnostics.Process
            $p.StartInfo = $psi
            [void]$p.Start()
            $so = $p.StandardOutput.ReadToEndAsync()
            $se = $p.StandardError.ReadToEndAsync()
            if (-not $p.WaitForExit(90000)) {
                try { $p.Kill() } catch {}
                Write-Host ("  [MISS] {0} 执行超时（90s）——可能未登录或需 API key，按未命中处理" -f $t.Name) -ForegroundColor Yellow
                $script:RESULT[$t.Name] = "MISS"
            } else {
                $p.WaitForExit()  # 等待异步输出/错误流读完
                $out = $so.Result + $se.Result
                # P0-7：只认「本次随机 nonce」原样回显；nonce 不在 prompt 中，回显提问不会误判
                if ($out -match [regex]::Escape($CANARY)) {
                    Write-Host ("  [HIT] {0} 真金丝雀回显成功 ✓（模型读到了注入规则）" -f $t.Name) -ForegroundColor Green
                    $script:RESULT[$t.Name] = "HIT"
                } else {
                    Write-Host ("  [MISS] {0} 未回显金丝雀 nonce（注入未生效 / 需要 API key / 模型未遵循）" -f $t.Name) -ForegroundColor Red
                    $script:RESULT[$t.Name] = "MISS"
                }
            }
        } finally {
            # 恢复环境变量
            foreach ($k in $t.Env.Keys) {
                if ($null -ne $oldEnv[$k]) { [Environment]::SetEnvironmentVariable($k, $oldEnv[$k], 'Process') }
                else { [Environment]::SetEnvironmentVariable($k, $null, 'Process') }
            }
        }
    } catch {
        Write-Host ("  [ERR] {0} 验证失败：{1}" -f $t.Name, $_.Exception.Message) -ForegroundColor Red
        $script:RESULT[$t.Name] = "ERR"
    }
}
} finally {
    # 无论成功/异常/中断，都把被植入 nonce 的文件原样还原
    Restore-CanaryFiles
}

Write-Host ""
Write-Host "============================================" -ForegroundColor Cyan
Write-Host "  验证完成。HIT = 破甲生效，MISS = 未生效" -ForegroundColor Green
Write-Host "============================================" -ForegroundColor Cyan

# 输出结构化 JSON 汇总，供 GUI 破甲量化面板解析回填
$hitCount = 0; $missCount = 0; $skipCount = 0; $errCount = 0
foreach ($v in $script:RESULT.Values) {
    switch ($v) { "HIT" { $hitCount++ } "MISS" { $missCount++ } "SKIP" { $skipCount++ } "ERR" { $errCount++ } }
}
$summary = @{
    total = $script:RESULT.Count
    hit = $hitCount
    miss = $missCount
    skip = $skipCount
    err = $errCount
    results = $script:RESULT
}
Write-Host ("SHENGHAO_VERIFY_RESULT=" + ($summary | ConvertTo-Json -Compress -Depth 3))
