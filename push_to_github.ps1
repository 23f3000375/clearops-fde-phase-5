# ClearOps Phase 5 - Pure ASCII Windows PowerShell 5.1 GitHub REST API Publisher
# Publishes standalone repository: https://github.com/23f3000375/clearops-fde-phase-5
# Enables GitHub Pages at:         https://23f3000375.github.io/clearops-fde-phase-5/

$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$Owner = "23f3000375"
$RepoName = "clearops-fde-phase-5"
$Branch = "main"

if (-not $env:GITHUB_TOKEN) {
    $sec = Read-Host "Paste your GitHub Personal Access Token (repo scope)" -AsSecureString
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
    $Token = [Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr)
} else {
    $Token = $env:GITHUB_TOKEN
}

if ([string]::IsNullOrWhiteSpace($Token)) {
    throw "GitHub token is required."
}

$Headers = @{
    Authorization          = "Bearer $Token"
    Accept                 = "application/vnd.github+json"
    "X-GitHub-Api-Version" = "2022-11-28"
    "User-Agent"           = "ClearOps-Phase5-Publisher"
}

Write-Host "[1/5] Checking or creating GitHub repository $Owner/$RepoName..." -ForegroundColor Cyan
$RepoUrl = "https://api.github.com/repos/$Owner/$RepoName"
$RepoCreatedNow = $false

try {
    $null = Invoke-RestMethod -Method Get -Uri $RepoUrl -Headers $Headers
    Write-Host "      Repository $Owner/$RepoName already exists." -ForegroundColor Green
} catch {
    $CreateBody = @{
        name        = $RepoName
        description = "ClearOps Phase 5 - Stateful LangGraph Expense & Invoice Resolution Agent with SQLite HITL Checkpoints, RBAC & Episodic Memory"
        private     = $false
        auto_init   = $true
    } | ConvertTo-Json -Depth 4

    $null = Invoke-RestMethod -Method Post -Uri "https://api.github.com/user/repos" -Headers $Headers -ContentType "application/json; charset=utf-8" -Body $CreateBody
    $RepoCreatedNow = $true
    Write-Host "      Created $Owner/$RepoName. Waiting 8s for GitHub DGit storage replicas to settle..." -ForegroundColor Yellow
    Start-Sleep -Seconds 8
}

$RootDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $RootDir

$ExcludedDirs = @(".git", "__pycache__", ".pytest_cache", ".venv", "venv", "node_modules")
$AllFiles = Get-ChildItem -Path $RootDir -Recurse -File | Where-Object {
    $rel = $_.FullName.Substring($RootDir.Length + 1).Replace("\", "/")
    $parts = $rel.Split("/")
    $skip = $false
    foreach ($p in $parts) {
        if ($ExcludedDirs -contains $p) { $skip = $true; break }
    }
    if ($rel.StartsWith(".github/workflows/")) { $skip = $true }
    if ($_.Name -match "\.(db|sqlite)(-shm|-wal)?$") { $skip = $true }
    if ($_.Name -eq ".env") { $skip = $true }
    -not $skip
}

Write-Host ("[2/5] Preparing " + $AllFiles.Count + " files for Git blob upload...") -ForegroundColor Cyan

$MaxAttempts = 4
$NewTree = $null
$BaseCommitSha = $null

for ($Attempt = 1; $Attempt -le $MaxAttempts; $Attempt++) {
    try {
        $RefObj = Invoke-RestMethod -Method Get -Uri "$RepoUrl/git/ref/heads/$Branch" -Headers $Headers
        $BaseCommitSha = $RefObj.object.sha
        $BaseCommit = Invoke-RestMethod -Method Get -Uri "$RepoUrl/git/commits/$BaseCommitSha" -Headers $Headers
        $BaseTreeSha = $BaseCommit.tree.sha

        $TreeItems = New-Object System.Collections.Generic.List[object]

        foreach ($File in $AllFiles) {
            $RelPath = $File.FullName.Substring($RootDir.Length + 1).Replace("\", "/")
            $Bytes = [System.IO.File]::ReadAllBytes($File.FullName)
            $B64 = [System.Convert]::ToBase64String($Bytes)

            $BlobBody = @{
                content  = $B64
                encoding = "base64"
            } | ConvertTo-Json -Compress

            $BlobResp = Invoke-RestMethod -Method Post -Uri "$RepoUrl/git/blobs" -Headers $Headers -ContentType "application/json; charset=utf-8" -Body $BlobBody
            $TreeItems.Add(@{
                path = $RelPath
                mode = "100644"
                type = "blob"
                sha  = $BlobResp.sha
            })
        }

        Write-Host "[3/5] Creating Git tree (attempt $Attempt/$MaxAttempts)..." -ForegroundColor Cyan
        $TreePayload = @{
            base_tree = $BaseTreeSha
            tree      = $TreeItems
        } | ConvertTo-Json -Depth 6 -Compress

        $NewTree = Invoke-RestMethod -Method Post -Uri "$RepoUrl/git/trees" -Headers $Headers -ContentType "application/json; charset=utf-8" -Body $TreePayload
        break
    } catch {
        if ($Attempt -eq $MaxAttempts) {
            throw $_
        }
        Write-Host "      Transient GitHub replica lag on attempt $Attempt. Retrying in 5 seconds..." -ForegroundColor Yellow
        Start-Sleep -Seconds 5
    }
}

Write-Host "[4/5] Creating commit and updating refs/heads/$Branch..." -ForegroundColor Cyan
$CommitPayload = @{
    message = "feat(phase-5): ClearOps LangGraph autonomous invoice agent, SQLite HITL checkpoints & episodic memory"
    tree    = $NewTree.sha
    parents = @($BaseCommitSha)
} | ConvertTo-Json -Depth 4

$NewCommit = Invoke-RestMethod -Method Post -Uri "$RepoUrl/git/commits" -Headers $Headers -ContentType "application/json; charset=utf-8" -Body $CommitPayload

$RefPayload = @{
    sha   = $NewCommit.sha
    force = $true
} | ConvertTo-Json

$null = Invoke-RestMethod -Method Patch -Uri "$RepoUrl/git/refs/heads/$Branch" -Headers $Headers -ContentType "application/json; charset=utf-8" -Body $RefPayload

Write-Host "[5/5] Configuring repository topics and enabling GitHub Pages..." -ForegroundColor Cyan
try {
    $TopicsPayload = @{
        names = @("langgraph", "agentic-ai", "human-in-the-loop", "fastapi", "sqlite", "enterprise-ai", "finops", "forward-deployed-engineer")
    } | ConvertTo-Json
    $null = Invoke-RestMethod -Method Put -Uri "$RepoUrl/topics" -Headers $Headers -ContentType "application/json; charset=utf-8" -Body $TopicsPayload
} catch {
    Write-Host "      Note: Topics update skipped." -ForegroundColor DarkGray
}

try {
    $PagesPayload = @{
        source = @{
            branch = $Branch
            path   = "/"
        }
    } | ConvertTo-Json -Depth 4
    $null = Invoke-RestMethod -Method Post -Uri "$RepoUrl/pages" -Headers $Headers -ContentType "application/json; charset=utf-8" -Body $PagesPayload
} catch {
    Write-Host "      GitHub Pages already active or queued." -ForegroundColor DarkGray
}

Write-Host ""
Write-Host "SUCCESS! ClearOps Phase 5 published:" -ForegroundColor Green
Write-Host "  Repo URL : https://github.com/$Owner/$RepoName" -ForegroundColor Green
Write-Host "  Live App : https://$Owner.github.io/$RepoName/" -ForegroundColor Green
