[CmdletBinding()]
param(
    [ValidateSet("claude", "antigravity", "copilot", "codex", "all")]
    [string]$Client = "all",

    [string]$ProjectDir = (Get-Location).Path,

    [switch]$Local,

    [switch]$DryRun
)

$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = (Resolve-Path (Join-Path $ScriptDir "..")).Path
$GitUrl = "git+https://github.com/ashton2914/Q-One-Plugin"

function Write-Log {
    param([string]$Message)
    Write-Host "[qone-plugin-install] $Message"
}

function Copy-Skills {
    param([string]$DestSkillsDir)
    $SourceSkills = Join-Path $RepoRoot "skills"
    if ($DryRun) {
        Write-Log "[dry-run] mkdir -p $DestSkillsDir"
        Get-ChildItem -Path $SourceSkills -Directory | ForEach-Object {
            Write-Log "[dry-run] sync skill $($_.Name) -> $(Join-Path $DestSkillsDir $_.Name)"
        }
        return
    }
    New-Item -ItemType Directory -Force -Path $DestSkillsDir | Out-Null
    Get-ChildItem -Path $SourceSkills -Directory | ForEach-Object {
        $Target = Join-Path $DestSkillsDir $_.Name
        if (Test-Path $Target) {
            Remove-Item -Recurse -Force $Target
        }
        Copy-Item -Recurse -Force $_.FullName $Target
    }
}

function Get-ServerConfig {
    param([bool]$IncludeType)
    if ($Local) {
        $Entry = [ordered]@{
            command = "python"
            args    = @("-m", "qone_plugin.server")
            env     = [ordered]@{
                PYTHONPATH   = (Join-Path $RepoRoot "src")
                QONE_MCP_URL = "http://127.0.0.1:47891/mcp"
            }
        }
    }
    else {
        $Entry = [ordered]@{
            command = "uvx"
            args    = @("--from", $GitUrl, "qone-plugin")
            env     = [ordered]@{
                QONE_MCP_URL = "http://127.0.0.1:47891/mcp"
            }
        }
    }

    if ($IncludeType) {
        $Typed = [ordered]@{ type = "stdio" }
        foreach ($Key in $Entry.Keys) {
            $Typed[$Key] = $Entry[$Key]
        }
        return $Typed
    }
    return $Entry
}

function ConvertTo-Hashtable {
    param([Parameter(ValueFromPipeline)]$InputObject)
    if ($null -eq $InputObject) { return $null }
    if ($InputObject -is [System.Collections.IDictionary]) {
        $Map = [ordered]@{}
        foreach ($Key in $InputObject.Keys) {
            $Map[$Key] = ConvertTo-Hashtable $InputObject[$Key]
        }
        return $Map
    }
    if ($InputObject -is [System.Management.Automation.PSCustomObject]) {
        $Map = [ordered]@{}
        foreach ($Prop in $InputObject.PSObject.Properties) {
            $Map[$Prop.Name] = ConvertTo-Hashtable $Prop.Value
        }
        return $Map
    }
    if ($InputObject -is [System.Collections.IEnumerable] -and -not ($InputObject -is [string])) {
        $List = @()
        foreach ($Item in $InputObject) {
            $List += ,(ConvertTo-Hashtable $Item)
        }
        return ,$List
    }
    return $InputObject
}

function Merge-JsonServer {
    param(
        [string]$TargetFile,
        [string]$RootKey,
        [bool]$IncludeType
    )
    if ($DryRun) {
        Write-Log "[dry-run] upsert $RootKey.qone-plugin in $TargetFile (local=$Local)"
        return
    }

    $Parent = Split-Path -Parent $TargetFile
    New-Item -ItemType Directory -Force -Path $Parent | Out-Null

    $Data = [ordered]@{}
    if (Test-Path $TargetFile) {
        $RawContent = Get-Content -Path $TargetFile -Raw -Encoding UTF8
        $Raw = if ($null -ne $RawContent) { $RawContent.Trim() } else { "" }
        if ($Raw) {
            $Parsed = ConvertTo-Hashtable ($Raw | ConvertFrom-Json)
            if ($null -ne $Parsed) {
                if (-not ($Parsed -is [System.Collections.IDictionary])) {
                    throw "Expected JSON object in $TargetFile"
                }
                $Data = $Parsed
            }
        }
    }
    if (-not $Data.Contains($RootKey) -or $null -eq $Data[$RootKey]) {
        $Data[$RootKey] = [ordered]@{}
    }
    $Data[$RootKey]["qone-plugin"] = Get-ServerConfig -IncludeType $IncludeType

    $Json = $Data | ConvertTo-Json -Depth 10
    Set-Content -Path $TargetFile -Value ($Json + "`n") -Encoding UTF8
}

function Upsert-CopilotInstructions {
    param([string]$TargetFile)
    if ($DryRun) {
        Write-Log "[dry-run] upsert Q-One-Plugin section in $TargetFile"
        return
    }

    $Parent = Split-Path -Parent $TargetFile
    New-Item -ItemType Directory -Force -Path $Parent | Out-Null

    $SrcContent = (Get-Content -Path (Join-Path $RepoRoot "clients/copilot/copilot-instructions.md") -Raw -Encoding UTF8).Trim()
    $BeginMarker = "<!-- BEGIN Q-ONE-PLUGIN -->"
    $EndMarker = "<!-- END Q-ONE-PLUGIN -->"
    $Block = "$BeginMarker`n$SrcContent`n$EndMarker"

    if (Test-Path $TargetFile) {
        $ExistingRaw = Get-Content -Path $TargetFile -Raw -Encoding UTF8
        $Existing = if ($null -ne $ExistingRaw) { $ExistingRaw } else { "" }
        $Pattern = [regex]::Escape($BeginMarker) + ".*?" + [regex]::Escape($EndMarker)
        if ([regex]::IsMatch($Existing, $Pattern, [System.Text.RegularExpressions.RegexOptions]::Singleline)) {
            $Updated = [regex]::Replace($Existing, $Pattern, $Block, [System.Text.RegularExpressions.RegexOptions]::Singleline).TrimEnd() + "`n"
        }
        else {
            $Sep = if ($Existing.Trim()) { "`n`n" } else { "" }
            $Updated = $Existing.TrimEnd() + $Sep + $Block + "`n"
        }
    }
    else {
        $Updated = $Block + "`n"
    }

    Set-Content -Path $TargetFile -Value $Updated -Encoding UTF8
}

function Upsert-CodexToml {
    param([string]$TargetFile)
    if ($DryRun) {
        Write-Log "[dry-run] upsert [mcp_servers.qone-plugin] in $TargetFile (local=$Local)"
        return
    }

    $Parent = Split-Path -Parent $TargetFile
    New-Item -ItemType Directory -Force -Path $Parent | Out-Null

    $EscapedSrc = (Join-Path $RepoRoot "src").Replace("\", "\\")
    if ($Local) {
        $Section = @"
[mcp_servers.qone-plugin]
command = "python"
args = ["-m", "qone_plugin.server"]

[mcp_servers.qone-plugin.env]
PYTHONPATH = "$EscapedSrc"
QONE_MCP_URL = "http://127.0.0.1:47891/mcp"
"@
    }
    else {
        $Section = @"
[mcp_servers.qone-plugin]
command = "uvx"
args = ["--from", "$GitUrl", "qone-plugin"]

[mcp_servers.qone-plugin.env]
QONE_MCP_URL = "http://127.0.0.1:47891/mcp"
"@
    }

    $Kept = New-Object System.Collections.Generic.List[string]
    if (Test-Path $TargetFile) {
        $Lines = Get-Content -Path $TargetFile -Encoding UTF8
        $Skip = $false
        foreach ($Line in $Lines) {
            if ($Line -match '^\s*\[+([^\]]+)\]+(?:\s*#.*)?\s*$') {
                $TableName = $Matches[1].Trim()
                if ($TableName -eq "mcp_servers.qone-plugin" -or $TableName.StartsWith("mcp_servers.qone-plugin.")) {
                    $Skip = $true
                    continue
                }
                $Skip = $false
            }
            if (-not $Skip) {
                $Kept.Add($Line)
            }
        }
    }

    $Cleaned = ($Kept -join "`n").TrimEnd()
    $Updated = if ($Cleaned) { "$Cleaned`n`n$Section`n" } else { "$Section`n" }
    Set-Content -Path $TargetFile -Value $Updated -Encoding UTF8
}

function Install-Claude {
    $PluginDir = Join-Path $HOME ".claude/plugins/qone-plugin"
    $SkillsDir = Join-Path $HOME ".claude/skills"
    Write-Log "Installing Claude Code plugin & skills..."
    if ($DryRun) {
        Write-Log "[dry-run] mkdir -p $(Join-Path $PluginDir '.claude-plugin')"
        Write-Log "[dry-run] copy plugin.json -> $(Join-Path $PluginDir '.claude-plugin/plugin.json')"
    }
    else {
        New-Item -ItemType Directory -Force -Path (Join-Path $PluginDir ".claude-plugin") | Out-Null
        Copy-Item -Force (Join-Path $RepoRoot "clients/claude-code/.claude-plugin/plugin.json") (Join-Path $PluginDir ".claude-plugin/plugin.json")
    }
    Merge-JsonServer -TargetFile (Join-Path $PluginDir ".mcp.json") -RootKey "mcpServers" -IncludeType $false
    Copy-Skills -DestSkillsDir (Join-Path $PluginDir "skills")
    Copy-Skills -DestSkillsDir $SkillsDir
}

function Install-Antigravity {
    $PluginDir = Join-Path $HOME ".gemini/config/plugins/qone-plugin"
    Write-Log "Installing Antigravity plugin bundle to $PluginDir..."
    if ($DryRun) {
        Write-Log "[dry-run] mkdir -p $PluginDir/assets"
        Write-Log "[dry-run] copy plugin.json -> $(Join-Path $PluginDir 'plugin.json')"
        Write-Log "[dry-run] copy README.md -> $(Join-Path $PluginDir 'README.md')"
        Write-Log "[dry-run] copy assets/logo.svg -> $(Join-Path $PluginDir 'assets/logo.svg')"
    }
    else {
        New-Item -ItemType Directory -Force -Path (Join-Path $PluginDir "assets") | Out-Null
        Copy-Item -Force (Join-Path $RepoRoot "clients/antigravity/plugin.json") (Join-Path $PluginDir "plugin.json")
        Copy-Item -Force (Join-Path $RepoRoot "README.md") (Join-Path $PluginDir "README.md")
        Copy-Item -Force (Join-Path $RepoRoot "assets/logo.svg") (Join-Path $PluginDir "assets/logo.svg")
    }
    Merge-JsonServer -TargetFile (Join-Path $PluginDir "mcp_config.json") -RootKey "mcpServers" -IncludeType $false
    Copy-Skills -DestSkillsDir (Join-Path $PluginDir "skills")
}

function Install-Copilot {
    $VscodeMcp = Join-Path $ProjectDir ".vscode/mcp.json"
    $GhSkills = Join-Path $ProjectDir ".github/skills"
    $GhInstr = Join-Path $ProjectDir ".github/copilot-instructions.md"
    Write-Log "Installing GitHub Copilot MCP config, instructions & skills into $ProjectDir..."
    Merge-JsonServer -TargetFile $VscodeMcp -RootKey "servers" -IncludeType $true
    Copy-Skills -DestSkillsDir $GhSkills
    Upsert-CopilotInstructions -TargetFile $GhInstr
}

function Install-Codex {
    $CodexCfg = Join-Path $HOME ".codex/config.toml"
    $CodexSkills = Join-Path $HOME ".codex/skills"
    Write-Log "Installing OpenAI Codex MCP config & skills..."
    Upsert-CodexToml -TargetFile $CodexCfg
    Copy-Skills -DestSkillsDir $CodexSkills
}

switch ($Client) {
    "claude" { Install-Claude }
    "antigravity" { Install-Antigravity }
    "copilot" { Install-Copilot }
    "codex" { Install-Codex }
    "all" {
        Install-Claude
        Install-Antigravity
        Install-Copilot
        Install-Codex
    }
}

Write-Log "Done (client=$Client, dry_run=$DryRun, local=$Local)."
