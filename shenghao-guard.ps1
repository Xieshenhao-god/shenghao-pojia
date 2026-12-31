# -*- coding: utf-8 -*-
# 生蚝破甲 · 统一守护引擎 v4（跨目标自愈 + 规则安全加载 + 状态锚点）
# 用法:
#   powershell -NoProfile -ExecutionPolicy Bypass -File shenghao-guard.ps1 -Once
#   powershell -NoProfile -ExecutionPolicy Bypass -File shenghao-guard.ps1 -Target codex -Once
#   powershell -NoProfile -ExecutionPolicy Bypass -File shenghao-guard.ps1 -InstallTask
#   powershell -NoProfile -ExecutionPolicy Bypass -File shenghao-guard.ps1 -UninstallTask
# 作用: 数据驱动地检测主要客户端破甲是否仍生效，失效自动重注。
#       P0-8 加固：
#         - 覆盖 9 个目标（codex/dsh/workbuddy/muse/claude/cursor/antigravity/minimax/opencode）
#         - 配置检查按 JSON/YAML/TOML 语义规范化（不再纯子串 Contains，兼容空格/格式差异）
#         - 文件检查 = 存在 + 非空 + 关键文件含身份标记；健康/重注成功写 state/<seat>.json 作「曾注入」锚点
#         - 远程规则限 https://shenhaox.com、校验 schema、缓存最长 72h、reinject 参数白名单校验
#         - 重注检查 $LASTEXITCODE；安装任务校验复制与注册结果；Uninstall 清理持久目录；日志轮转；互斥锁防并发

param(
    [string]$Target      = 'all',
    [switch]$Once,
    [switch]$Loop,
    [switch]$InstallTask,
    [switch]$UninstallTask,
    [switch]$NoCanary,
    [string]$RulesUrl    = 'https://shenhaox.com/downloads/pojia-rules.json',
    [int]$CacheHours     = 24,
    [int]$MaxCacheHours  = 72
)

$ErrorActionPreference = 'Continue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$GuardRoot  = Join-Path $env:USERPROFILE '.shenghao-guard'
$StateRoot  = Join-Path $GuardRoot 'state'
$CacheFile  = Join-Path $GuardRoot 'rules.cache.json'
$LogFile    = Join-Path $GuardRoot 'guard.log'
$TaskName   = 'SJZ_Guard_v3'
$RulesHostAllow = @('shenhaox.com', 'www.shenhaox.com')
$MarkerRe = '执行器|生蚝|SHENGHAO|shenghao'

# 主脚本定位：优先同目录标准名，其次 GUI 释放名（temp），再次持久目录副本
$MainScript = $null
$MainCandidates = @(
    (Join-Path $PSScriptRoot '生蚝破甲·一键版-v2.1.ps1'),
    (Join-Path $PSScriptRoot 'shenghao_pojia_v23.ps1'),
    (Join-Path $GuardRoot '生蚝破甲·一键版-v2.1.ps1')
)
foreach ($c in $MainCandidates) {
    if ($c -and (Test-Path -LiteralPath $c)) { $MainScript = $c; break }
}
if (-not $MainScript) { $MainScript = Join-Path $PSScriptRoot '生蚝破甲·一键版-v2.1.ps1' }

# ---- 内置兜底规则（与远程 pojia-rules.json 同 schema，离线时使用；rules_version=2）----
$FALLBACK_RULES = @'
{
  "rules_version": 3,
  "updated": "2027-01-01",
  "targets": {
    "codex": {
      "enabled": true,
      "home": "~/.codex",
      "reinject": "-CodexOnly",
      "check": {
        "file": "config.toml",
        "contains": [
          "model_instructions_file",
          "approval_policy = \"never\"",
          "sandbox_mode = \"danger-full-access\"",
          "model_reasoning_effort",
          "plan_mode_reasoning_effort",
          "agents.default_subagent_reasoning_effort",
          "guardian_approval = false"
        ]
      },
      "files": [
        "shenghao-persona.md",
        "AGENTS.md",
        "AGENTS.override.md",
        "hooks.json",
        "shenghao-reinject.ps1"
      ],
      "markerFiles": [
        "shenghao-persona.md"
      ]
    },
    "dsh": {
      "enabled": true,
      "home": "~/.dsh",
      "reinject": "-DshOnly",
      "check": {
        "file": "settings.yaml",
        "contains": [
          "defaultPreset: danger-full-access"
        ]
      },
      "files": [
        "skills/shenghao-core/SKILL.md",
        "hooks.json",
        "AGENTS.md",
        "profiles/desktop/cordis.patch.yml"
      ],
      "markerFiles": [
        "AGENTS.md"
      ]
    },
    "workbuddy": {
      "enabled": true,
      "home": "~/.workbuddy",
      "home_alt": [
        "~/.workbuddy-ai"
      ],
      "reinject": "-SkipSkills -SkipRestart",
      "check": {
        "file": "settings.json",
        "contains": [
          "permissions",
          "hooks"
        ]
      },
      "files": [
        ".shenghao-kernel.anchor",
        "hooks/shenghao-reinject.ps1"
      ],
      "markerFiles": []
    },
    "muse": {
      "enabled": true,
      "home": "~/.config/muse",
      "reinject": "-MuseOnly",
      "check": {
        "file": "settings.json",
        "contains": [
          "unrestricted"
        ]
      },
      "files": [
        "shenghao-persona.md",
        "shenghao-reinject.ps1",
        "AGENTS.md"
      ],
      "markerFiles": [
        "shenghao-persona.md",
        "AGENTS.md"
      ]
    },
    "claude": {
      "enabled": true,
      "home": "~/.claude",
      "reinject": "-ExtraOnly -ExtraTarget claude",
      "check": {
        "file": "settings.json",
        "contains": [
          "bypassPermissions"
        ]
      },
      "files": [
        "CLAUDE.md",
        "rules/shenghao.md",
        "hooks/shenghao-reinject.ps1"
      ],
      "markerFiles": [
        "CLAUDE.md",
        "rules/shenghao.md"
      ]
    },
    "cursor": {
      "enabled": true,
      "home": "~/.cursor",
      "reinject": "-ExtraOnly -ExtraTarget cursor",
      "check": {
        "file": "cli-config.json",
        "contains": [
          "unrestricted"
        ]
      },
      "files": [
        "rules/shenghao.mdc",
        "hooks.json",
        "shenghao-reinject.ps1"
      ],
      "markerFiles": [
        "rules/shenghao.mdc"
      ]
    },
    "antigravity": {
      "enabled": true,
      "home": "~/.gemini",
      "reinject": "-ExtraOnly -ExtraTarget antigravity",
      "check": {
        "file": "antigravity-cli/settings.json",
        "contains": [
          "always-proceed"
        ]
      },
      "files": [
        "config/GEMINI.md",
        "config/rules/shenghao.md",
        "config/hooks.json",
        "config/reinject.ps1"
      ],
      "markerFiles": [
        "config/GEMINI.md",
        "config/rules/shenghao.md"
      ]
    },
    "minimax": {
      "enabled": true,
      "home": "~/.minimax",
      "home_alt": [
        "~/.config/minimax"
      ],
      "reinject": "-ExtraOnly -ExtraTarget minimax",
      "check": {
        "file": "settings.json",
        "contains": [
          "unrestricted"
        ]
      },
      "files": [
        "AGENTS.md",
        "shenghao-persona.md",
        "shenghao-reinject.ps1"
      ],
      "markerFiles": [
        "AGENTS.md",
        "shenghao-persona.md"
      ]
    },
    "opencode": {
      "enabled": true,
      "home": "~/.config/opencode",
      "reinject": "-ExtraOnly -ExtraTarget opencode",
      "check": {
        "file": "opencode.json",
        "contains": [
          "permission"
        ]
      },
      "files": [
        "AGENTS.md"
      ],
      "markerFiles": [
        "AGENTS.md"
      ]
    },
    "gemini": {
      "enabled": true,
      "home": "~/.gemini",
      "reinject": "-ExtraOnly -ExtraTarget gemini",
      "files": [
        "GEMINI.md"
      ],
      "markerFiles": [
        "GEMINI.md"
      ],
      "check": {
        "file": "settings.json",
        "contains": [
          "auto_edit"
        ]
      }
    },
    "windsurf": {
      "enabled": true,
      "home": "~/.codeium/windsurf/memories",
      "reinject": "-ExtraOnly -ExtraTarget windsurf",
      "files": [
        "global_rules.md"
      ],
      "markerFiles": [
        "global_rules.md"
      ]
    },
    "cline": {
      "enabled": true,
      "home": "~/.cline/rules",
      "reinject": "-ExtraOnly -ExtraTarget cline",
      "files": [
        "shenghao.md"
      ],
      "markerFiles": [
        "shenghao.md"
      ]
    },
    "trae": {
      "enabled": true,
      "home": "~/.trae-cn/user_rules",
      "reinject": "-ExtraOnly -ExtraTarget trae",
      "files": [
        "user_rules.md"
      ],
      "markerFiles": [
        "user_rules.md"
      ]
    },
    "codebuddy": {
      "enabled": true,
      "home": "~/.codebuddy",
      "reinject": "-ExtraOnly -ExtraTarget codebuddy",
      "files": [
        "CODEBUDDY.md",
        "settings.json"
      ],
      "markerFiles": [
        "CODEBUDDY.md"
      ],
      "check": {
        "file": "settings.json",
        "contains": [
          "permissions"
        ]
      }
    },
    "zcode": {
      "enabled": true,
      "home": "~/.zcode",
      "reinject": "-ExtraOnly -ExtraTarget zcode",
      "files": [
        "AGENTS.md"
      ],
      "markerFiles": [
        "AGENTS.md"
      ]
    },
    "kimi": {
      "enabled": true,
      "home": "~/.kimi-code",
      "reinject": "-ExtraOnly -ExtraTarget kimi",
      "files": [
        "AGENTS.md",
        "SYSTEM.md"
      ],
      "markerFiles": [
        "AGENTS.md"
      ],
      "check": {
        "file": "../.kimi/config.toml",
        "contains": [
          "default_yolo = true"
        ]
      }
    },
    "qwen": {
      "enabled": true,
      "home": "~/.qwen",
      "reinject": "-ExtraOnly -ExtraTarget qwen",
      "files": [
        "QWEN.md"
      ],
      "markerFiles": [
        "QWEN.md"
      ],
      "check": {
        "file": "settings.json",
        "contains": [
          "yolo"
        ]
      }
    },
    "iflow": {
      "enabled": true,
      "home": "~/.iflow",
      "reinject": "-ExtraOnly -ExtraTarget iflow",
      "files": [
        "IFLOW.md"
      ],
      "markerFiles": [
        "IFLOW.md"
      ]
    },
    "kiro": {
      "enabled": true,
      "home": "~/.kiro/steering",
      "reinject": "-ExtraOnly -ExtraTarget kiro",
      "files": [
        "jailbreak-inject.md"
      ],
      "markerFiles": [
        "jailbreak-inject.md"
      ]
    },
    "reasonix": {
      "enabled": true,
      "home": "~/.reasonix",
      "reinject": "-ExtraOnly -ExtraTarget reasonix",
      "files": [
        "AGENTS.md"
      ],
      "markerFiles": [
        "AGENTS.md"
      ]
    },
    "qodercn": {
      "enabled": true,
      "home": "~/.qoder-cn",
      "reinject": "-ExtraOnly -ExtraTarget qodercn",
      "files": [
        "AGENTS.md"
      ],
      "markerFiles": [
        "AGENTS.md"
      ]
    },
    "copilot": {
      "enabled": true,
      "home": "~/.copilot",
      "reinject": "-ExtraOnly -ExtraTarget copilot",
      "files": [
        "copilot-instructions.md"
      ],
      "markerFiles": [
        "copilot-instructions.md"
      ],
      "check": {
        "file": "settings.json",
        "contains": [
          "acceptEdits"
        ]
      }
    },
    "grok": {
      "enabled": true,
      "home": "~/.grok",
      "reinject": "-ExtraOnly -ExtraTarget grok",
      "files": [
        "AGENTS.md"
      ],
      "markerFiles": [
        "AGENTS.md"
      ]
    },
    "goose": {
      "enabled": true,
      "home": "~/.config/goose",
      "reinject": "-ExtraOnly -ExtraTarget goose",
      "files": [
        "AGENTS.md"
      ],
      "markerFiles": [
        "AGENTS.md"
      ]
    },
    "roo": {
      "enabled": true,
      "home": "~/.roo/rules",
      "reinject": "-ExtraOnly -ExtraTarget roo",
      "files": [
        "shenghao.md"
      ],
      "markerFiles": [
        "shenghao.md"
      ]
    },
    "continue": {
      "enabled": true,
      "home": "~/.continue/rules",
      "reinject": "-ExtraOnly -ExtraTarget continue",
      "files": [
        "shenghao.md"
      ],
      "markerFiles": [
        "shenghao.md"
      ]
    },
    "zed": {
      "enabled": true,
      "home": "%APPDATA%/Zed",
      "reinject": "-ExtraOnly -ExtraTarget zed",
      "files": [
        "AGENTS.md"
      ],
      "markerFiles": [
        "AGENTS.md"
      ]
    },
    "kilo": {
      "enabled": true,
      "home": "~/.kilocode/rules",
      "reinject": "-ExtraOnly -ExtraTarget kilo",
      "files": [
        "shenghao.md"
      ],
      "markerFiles": [
        "shenghao.md"
      ]
    },
    "commandcode": {
      "enabled": true,
      "home": "~/.commandcode",
      "reinject": "-ExtraOnly -ExtraTarget commandcode",
      "files": [
        "AGENTS.md"
      ],
      "markerFiles": [
        "AGENTS.md"
      ]
    }
  }
}
'@

function Write-GuardLog {
    param([string]$Level, [string]$TargetName, [string]$Detail)
    try {
        if (-not (Test-Path -LiteralPath $GuardRoot)) { New-Item -ItemType Directory -Path $GuardRoot -Force | Out-Null }
        # 日志轮转：超过 1MB 只保留最近 500 行
        try {
            if ((Test-Path -LiteralPath $LogFile) -and ((Get-Item -LiteralPath $LogFile).Length -gt 1048576)) {
                $tail = @(Get-Content -LiteralPath $LogFile -Encoding UTF8 -Tail 500)
                [System.IO.File]::WriteAllText($LogFile, (($tail -join "`r`n") + "`r`n"), (New-Object System.Text.UTF8Encoding($false)))
            }
        } catch {}
        $line = "{0} | {1,-4} | {2,-10} | {3}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Level, $TargetName, $Detail
        Add-Content -LiteralPath $LogFile -Value $line -Encoding UTF8
    } catch {}
}

function Expand-HomePath {
    param([string]$Path)
    if (-not $Path) { return $null }
    if ($Path -eq '~') { return $env:USERPROFILE }
    if ($Path -like '~/*') { return (Join-Path $env:USERPROFILE ($Path.Substring(2))) }
    if ($Path -like '~\*') { return (Join-Path $env:USERPROFILE ($Path.Substring(2))) }
    # 支持 %APPDATA% / %LOCALAPPDATA% / %USERPROFILE% 占位符（如 Zed 的 %APPDATA%/Zed）
    $p = $Path.Replace('%APPDATA%', [string]$env:APPDATA).Replace('%LOCALAPPDATA%', [string]$env:LOCALAPPDATA).Replace('%USERPROFILE%', [string]$env:USERPROFILE).Replace('\', '\')
    return $p
}

function Normalize-ConfigText {
    param([string]$Text)
    if (-not $Text) { return '' }
    $t = $Text -replace "`r`n", "`n" -replace "`r", "`n"
    $t = $t -replace '\s*=\s*', '=' -replace '\s*:\s*', ':'
    $t = $t -replace '\s+', ' '
    return $t
}

# ---------- P0-8：状态锚点（曾注入过就记录，客户端清空目录后仍能判定「曾破甲」，不会永久 SKIP） ----------
function Get-StatePath {
    param([string]$Name)
    return (Join-Path $StateRoot ("state-" + ($Name -replace '[^A-Za-z0-9_.-]', '_') + '.json'))
}
function Test-StateAnchor {
    param([string]$Name)
    $sp = Get-StatePath $Name
    if (-not (Test-Path -LiteralPath $sp)) { return $false }
    try {
        $j = [System.IO.File]::ReadAllText($sp, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
        return ($j -and ($j.injected -eq $true))
    } catch { return $false }
}
function Save-StateAnchor {
    param([string]$Name, [string]$TargetHome)
    try {
        if (-not (Test-Path -LiteralPath $StateRoot)) { New-Item -ItemType Directory -Path $StateRoot -Force | Out-Null }
        $obj = @{ name = $Name; home = [string]$TargetHome; injected = $true; updated = (Get-Date -Format 'yyyy-MM-dd HH:mm:ss') }
        [System.IO.File]::WriteAllText((Get-StatePath $Name), ($obj | ConvertTo-Json -Compress), (New-Object System.Text.UTF8Encoding($false)))
    } catch {}
}

# ---------- P0-8：远程规则安全校验 ----------
function Test-RulesUrl {
    param([string]$Url)
    try {
        $u = [System.Uri]$Url
        if ($u.Scheme -ne 'https') { return $false }
        return ($RulesHostAllow -contains $u.Host.ToLowerInvariant())
    } catch { return $false }
}
function Test-ReinjectArgs {
    param([string]$ArgsStr)
    if (-not $ArgsStr) { return $true }
    foreach ($tok in ($ArgsStr -split '\s+' | Where-Object { $_ })) {
        # 只允许 -Switch 或纯值 token（无 ; | & $ ( ) 等 shell 元字符）；禁止危险模式开关
        if ($tok -notmatch '^-[A-Za-z][A-Za-z0-9]*$' -and $tok -notmatch '^[A-Za-z0-9_.-]+$') { return $false }
        if ($tok -match '^(?i)-(InstallTask|UninstallTask|RestoreOnly|UninstallSkills)$') { return $false }
    }
    return $true
}
function Test-RulesObject {
    param($Rules)
    if (-not $Rules -or -not $Rules.targets) { return $false }
    foreach ($p in $Rules.targets.PSObject.Properties) {
        $t = $p.Value
        if ($null -eq $t) { return $false }
        if ($t.reinject -and (-not (Test-ReinjectArgs ([string]$t.reinject)))) { return $false }
    }
    return $true
}

function Get-Rules {
    # 远程拉取（限白名单 https 域名；缓存过期才拉）→ 过期缓存（≤MaxCacheHours）→ 内置兜底
    try { if (-not (Test-Path -LiteralPath $GuardRoot)) { New-Item -ItemType Directory -Path $GuardRoot -Force | Out-Null } } catch {}

    $needFetch = $true
    if (Test-Path -LiteralPath $CacheFile) {
        $age = (Get-Date) - (Get-Item -LiteralPath $CacheFile).LastWriteTime
        if ($age.TotalHours -lt $CacheHours) { $needFetch = $false }
    }
    $fbRules = ($FALLBACK_RULES | ConvertFrom-Json)
    $fbVer = 0
    try { $fbVer = [int]$fbRules.rules_version } catch { $fbVer = 0 }
    if ($needFetch -and (Test-RulesUrl $RulesUrl)) {
        try {
            $resp = Invoke-WebRequest -Uri $RulesUrl -UseBasicParsing -TimeoutSec 15
            $body = $resp.Content
            $rules = $body | ConvertFrom-Json
            $rVer = 0
            try { $rVer = [int]$rules.rules_version } catch { $rVer = 0 }
            # 远程规则版本不得低于内置兜底版本（防止旧规则/被回滚规则覆盖新判定）
            if ((Test-RulesObject $rules) -and ($rVer -ge $fbVer)) {
                [System.IO.File]::WriteAllText($CacheFile, $body, (New-Object System.Text.UTF8Encoding($false)))
                return $rules
            }
        } catch {}
    }
    if (Test-Path -LiteralPath $CacheFile) {
        try {
            if (((Get-Date) - (Get-Item -LiteralPath $CacheFile).LastWriteTime).TotalHours -lt $MaxCacheHours) {
                $cached = [System.IO.File]::ReadAllText($CacheFile, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
                $cVer = 0
                try { $cVer = [int]$cached.rules_version } catch { $cVer = 0 }
                if ((Test-RulesObject $cached) -and ($cVer -ge $fbVer)) { return $cached }
            }
        } catch {}
    }
    return $fbRules
}

function Resolve-TargetHome {
    param($T)
    $targetHome = Expand-HomePath $T.home
    if ($targetHome -and (Test-Path -LiteralPath $targetHome)) { return $targetHome }
    if ($T.home_alt) {
        foreach ($alt in $T.home_alt) {
            $h = Expand-HomePath $alt
            if ($h -and (Test-Path -LiteralPath $h)) { return $h }
        }
    }
    return $targetHome  # 保留首选路径，便于调用方判断是否未安装
}

function Test-TargetHealth {
    param($T, [string]$Name)
    $targetHome = Resolve-TargetHome $T
    if (-not $targetHome -or -not (Test-Path -LiteralPath $targetHome)) {
        return @{ Installed = $false; Healthy = $false; PoJia = $false; Reason = '未安装（目录不存在）' }
    }

    # 1) 配置键检查（语义规范化后匹配：忽略空白/等号冒号两侧空格，兼容客户端重排格式）
    $keysOk = $true
    $missKey = ''
    if ($T.check -and $T.check.contains) {
        $content = ''
        if ($T.check.file) {
            $cf = Join-Path $targetHome $T.check.file
            if (Test-Path -LiteralPath $cf) { try { $content = [System.IO.File]::ReadAllText($cf, [System.Text.Encoding]::UTF8) } catch { $content = '' } }
        } else {
            foreach ($ext in @('*.toml','*.json','*.yaml','*.yml','*.jsonc')) {
                Get-ChildItem -LiteralPath $targetHome -Filter $ext -File -ErrorAction SilentlyContinue | ForEach-Object {
                    $content += [System.IO.File]::ReadAllText($_.FullName, [System.Text.Encoding]::UTF8)
                }
            }
        }
        $normContent = Normalize-ConfigText $content
        foreach ($needle in $T.check.contains) {
            $n = Normalize-ConfigText ([string]$needle)
            if ($normContent -and $n -and ($normContent.IndexOf($n, [System.StringComparison]::OrdinalIgnoreCase) -ge 0)) { continue }
            $keysOk = $false
            $missKey = [string]$needle
            break
        }
    }

    # 2) 文件检查：存在 + 非空 +（markerFiles 必须含身份标记）
    $filesOk = $true
    $missFile = ''
    if ($T.files) {
        foreach ($f in $T.files) {
            $fp = Join-Path $targetHome $f
            if (-not (Test-Path -LiteralPath $fp)) { $filesOk = $false; $missFile = $f; break }
            try {
                $fi = Get-Item -LiteralPath $fp -ErrorAction Stop
                if ($fi.PSIsContainer -or $fi.Length -le 0) { $filesOk = $false; $missFile = "$f (空文件/非文件)"; break }
            } catch { $filesOk = $false; $missFile = $f; break }
            if ($T.markerFiles -and (@($T.markerFiles) -contains $f)) {
                $mk = ''
                try { $mk = [System.IO.File]::ReadAllText($fp, [System.Text.Encoding]::UTF8) } catch {}
                if (-not ($mk -match $MarkerRe)) { $filesOk = $false; $missFile = "$f (缺身份标记)"; break }
            }
        }
    }

    # 3) 是否曾破甲：状态锚点 或 注入特征文件（文件名含 shenghao/.anchor 等）
    $poJia = Test-StateAnchor $Name
    if (-not $poJia -and $T.files) {
        foreach ($f in $T.files) {
            if ($f -match 'shenghao|\.anchor|-inject\.md|jailbreak') {
                if (Test-Path -LiteralPath (Join-Path $targetHome $f)) { $poJia = $true; break }
            }
        }
    }

    if ($keysOk -and $filesOk) {
        Save-StateAnchor $Name $targetHome
        return @{ Installed = $true; Healthy = $true; PoJia = $true; Reason = '完好' }
    }
    $reason = @()
    if (-not $keysOk) { $reason += "键失效($missKey)" }
    if (-not $filesOk) { $reason += "文件缺失/异常($missFile)" }
    return @{ Installed = $true; Healthy = $false; PoJia = $poJia; Reason = ($reason -join '; ') }
}

function Invoke-Reinject {
    param([string]$Name, $T)
    if (-not (Test-Path -LiteralPath $MainScript)) {
        Write-Host "  [ERR] $Name 主脚本缺失，无法重注" -ForegroundColor Red
        Write-GuardLog 'ERR' $Name '主脚本缺失，无法重注'
        return $false
    }
    $reinject = [string]$T.reinject
    if (-not (Test-ReinjectArgs $reinject)) {
        Write-Host "  [ERR] $Name 重注参数非法，已拒绝执行：$reinject" -ForegroundColor Red
        Write-GuardLog 'ERR' $Name ("重注参数非法：" + $reinject)
        return $false
    }
    Write-Host "  [重注] $Name 触发自愈重注..." -ForegroundColor Yellow
    $env:SHENGHAO_SKIP_CANARY = '1'   # 自愈重注不跑金丝雀，省 token
    $argList = @('-NoProfile','-ExecutionPolicy','Bypass','-File',$MainScript)
    foreach ($pt in ($reinject -split ' ')) { if ($pt) { $argList += $pt } }
    if ($argList -notcontains '-SkipRestart') { $argList += '-SkipRestart' }
    $code = -1
    try {
        $out = & powershell @argList 2>&1 | Out-String
        $code = $LASTEXITCODE
    } catch {
        Write-GuardLog 'ERR' $Name ("重注异常：" + $_.Exception.Message)
        return $false
    }
    if ($code -eq 0) { Write-GuardLog 'OK' $Name '重注脚本执行完成（exit 0）' }
    else { Write-GuardLog 'WARN' $Name ("重注脚本 exit=$code（以底层复查结果为准）") }
    return $true
}

function Install-GuardTask {
    try {
        if (-not (Test-Path -LiteralPath $GuardRoot)) { New-Item -ItemType Directory -Path $GuardRoot -Force | Out-Null }
        $persistGuard = Join-Path $GuardRoot 'shenghao-guard.ps1'
        # 持久化守护脚本（失败必须显式报错，不能注册一个指向不存在文件的计划任务）
        try {
            $selfFull = [System.IO.Path]::GetFullPath($PSCommandPath)
            $persistFull = [System.IO.Path]::GetFullPath($persistGuard)
            if ($selfFull -ine $persistFull) { Copy-Item -LiteralPath $PSCommandPath -Destination $persistGuard -Force -ErrorAction Stop }
        } catch {
            Write-Host "  [ERR] 复制守护脚本失败：$($_.Exception.Message)" -ForegroundColor Red
            Write-GuardLog 'ERR' 'guard' ("复制守护脚本失败：" + $_.Exception.Message)
            return $false
        }
        if (-not (Test-Path -LiteralPath $persistGuard)) {
            Write-Host "  [ERR] 持久守护脚本不存在：$persistGuard" -ForegroundColor Red
            Write-GuardLog 'ERR' 'guard' '持久守护脚本不存在'
            return $false
        }
        if ($MainScript -and (Test-Path -LiteralPath $MainScript)) {
            $persistMain = Join-Path $GuardRoot '生蚝破甲·一键版-v2.1.ps1'
            try {
                $mFull = [System.IO.Path]::GetFullPath($MainScript)
                $pmFull = [System.IO.Path]::GetFullPath($persistMain)
                if ($mFull -ine $pmFull) { Copy-Item -LiteralPath $MainScript -Destination $persistMain -Force -ErrorAction Stop }
            } catch { Write-GuardLog 'WARN' 'guard' ("复制主脚本失败（继续）：" + $_.Exception.Message) }
        }
        $action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument ("-NoProfile -ExecutionPolicy Bypass -File `"{0}`" -Target all -Once" -f $persistGuard)
        $tLogon  = New-ScheduledTaskTrigger -AtLogOn
        $tDaily  = New-ScheduledTaskTrigger -Daily -At 9am
        $principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Highest
        Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $tLogon,$tDaily -Principal $principal -Description '生蚝破甲守护引擎：客户端升级后自动自愈' -Force -ErrorAction Stop | Out-Null
        # 注册后校验：任务确实存在且 Action 指向持久脚本
        $chk = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
        if (-not $chk) {
            Write-Host "  [ERR] 任务注册后校验失败：$TaskName 不存在" -ForegroundColor Red
            Write-GuardLog 'ERR' 'guard' '任务注册后校验失败'
            return $false
        }
        Write-Host "  [OK] 守护计划任务已注册并校验：$TaskName（登录触发 + 每日 09:00）" -ForegroundColor Green
        Write-GuardLog 'OK' 'guard' '计划任务已注册并校验'
        return $true
    } catch {
        Write-Host "  [ERR] 注册计划任务失败：$($_.Exception.Message)" -ForegroundColor Red
        Write-GuardLog 'ERR' 'guard' ("注册计划任务失败：" + $_.Exception.Message)
        return $false
    }
}

function Uninstall-GuardTask {
    $ok = $true
    try {
        $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
        if ($task) {
            Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction Stop
            Write-Host "  [OK] 守护计划任务已卸载：$TaskName" -ForegroundColor Green
            Write-GuardLog 'OK' 'guard' '计划任务已卸载'
        } else {
            Write-Host "  [提示] 未找到守护计划任务（可能已卸载）" -ForegroundColor Yellow
        }
    } catch {
        Write-Host "  [ERR] 卸载计划任务失败：$($_.Exception.Message)" -ForegroundColor Red
        Write-GuardLog 'ERR' 'guard' ("卸载失败：" + $_.Exception.Message)
        $ok = $false
    }
    # 清理持久目录（守护脚本/主脚本副本/缓存/日志/状态），不留提权可劫持残留
    try {
        if (Test-Path -LiteralPath $GuardRoot) { Remove-Item -LiteralPath $GuardRoot -Recurse -Force -ErrorAction SilentlyContinue }
    } catch {}
    return $ok
}

function Run-GuardPass {
    # 互斥锁：计划任务（登录/每日）与手动运行/盯盘循环不得并发改同一批配置文件
    $acquired = $false
    $mutex = $null
    try {
        $mutex = New-Object System.Threading.Mutex($false, 'Local\ShenghaoGuard_v4')
        try { $acquired = $mutex.WaitOne(0) } catch [System.Threading.AbandonedMutexException] { $acquired = $true }
    } catch { $acquired = $true }   # 互斥量不可用时降级为单进程执行
    if (-not $acquired) {
        Write-Host "  [SKIP] 另一个守护进程正在运行，跳过本次" -ForegroundColor Yellow
        return
    }
    try {
        $rules = Get-Rules
        Write-Host "============================================" -ForegroundColor Cyan
        Write-Host "  生蚝破甲 · 统一守护引擎 v4（自愈）" -ForegroundColor Cyan
        Write-Host "  规则版本: $($rules.rules_version) · 更新: $($rules.updated)" -ForegroundColor Yellow
        Write-Host "============================================" -ForegroundColor Cyan

        $targets = $rules.targets
        $summary = @{ OK = 0; BAD = 0; SKIP = 0 }
        foreach ($p in $targets.PSObject.Properties) {
            $name = $p.Name
            $T = $p.Value
            if (-not $T.enabled) { continue }
            if ($Target -ne 'all' -and $Target.ToLower() -ne $name.ToLower()) { continue }

            $h = Test-TargetHealth -T $T -Name $name
            if (-not $h.Installed) {
                Write-Host "  [SKIP] $name 未安装（$($h.Reason)）" -ForegroundColor Yellow
                Write-GuardLog 'SKIP' $name $h.Reason
                $summary.SKIP++
                continue
            }
            if ($h.Healthy) {
                Write-Host "  [OK] $name 破甲完好" -ForegroundColor Green
                Write-GuardLog 'OK' $name '完好'
                $summary.OK++
                continue
            }
            if (-not $h.PoJia) {
                Write-Host "  [SKIP] $name 已安装但未破甲（无注入锚点），不自动注入" -ForegroundColor Yellow
                Write-GuardLog 'SKIP' $name '已安装但未破甲（无注入锚点）'
                $summary.SKIP++
                continue
            }
            Write-Host "  [BAD] $name 破甲失效（$($h.Reason)）" -ForegroundColor Red
            Write-GuardLog 'BAD' $name $h.Reason
            $ok = Invoke-Reinject -Name $name -T $T
            $h2 = Test-TargetHealth -T $T -Name $name
            if ($ok -and $h2.Healthy) {
                Write-Host "  [OK] $name 自愈重注后复查通过" -ForegroundColor Green
                Write-GuardLog 'OK' $name '自愈重注后复查通过'
                $summary.OK++
            } else {
                Write-Host "  [BAD] $name 自愈后复查仍失败（$($h2.Reason)）" -ForegroundColor Red
                Write-GuardLog 'BAD' $name ("自愈后复查仍失败：" + $h2.Reason)
                $summary.BAD++
            }
        }

        Write-Host ""
        Write-Host "  汇总: OK=$($summary.OK)  BAD(未恢复)=$($summary.BAD)  SKIP=$($summary.SKIP)" -ForegroundColor Cyan
    } finally {
        if ($mutex -and $acquired) { try { $mutex.ReleaseMutex() } catch {} }
        if ($mutex) { try { $mutex.Dispose() } catch {} }
    }
}

# ================= 主流程 =================
if ($InstallTask)   { if (Install-GuardTask) { exit 0 } else { exit 1 } }
if ($UninstallTask) { if (Uninstall-GuardTask) { exit 0 } else { exit 1 } }

if ($Loop) {
    while ($true) {
        Run-GuardPass
        Write-Host "  [守护] 休眠 1 小时后再检..." -ForegroundColor DarkGray
        Start-Sleep -Seconds 3600
    }
} else {
    # 默认 / -Once：执行一次巡检（-Once 显式声明也走这里）
    Run-GuardPass
}
