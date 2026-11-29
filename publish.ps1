<#
.SYNOPSIS
    Set your git identity, commit the project, and (optionally) push it to GitHub.
    Runs in Windows PowerShell 5.1+ with Git for Windows. No WSL commands, no gh, no sudo.

.DESCRIPTION
    Run it from the repository folder (the WSL path works from Windows), e.g.

        cd \\wsl.localhost\Ubuntu\home\adarsh\Jane\asic_challange\protocol_emulator
        powershell -ExecutionPolicy Bypass -File .\publish.ps1 -Name "Your Name" -Email "you@example.com"

    That commits everything. Check the summary it prints, then push with:

        powershell -ExecutionPolicy Bypass -File .\publish.ps1 -Push

    The first push opens a browser window (Git Credential Manager, part of Git for Windows)
    to sign in to GitHub. No token or gh CLI is needed.

    What it does, in order:
      1. Checks git is installed and this is the protocol_emulator repository.
      2. Allows git to work on this folder (Git for Windows refuses folders inside WSL
         with a "dubious ownership" error until they are added to safe.directory).
      3. Sets user.name / user.email for THIS repository only (use -Global for all repos).
      4. Keeps line endings as LF (core.autocrlf false + .gitattributes).
      5. Stages everything (git add -A), restores the executable bit on the shell/python
         scripts (Windows git cannot see it on WSL files), and commits.
      6. With -Push: pushes the main branch to origin.

.PARAMETER Name
    Your name for commits. If omitted, the value already in git config is used, or you are asked.
.PARAMETER Email
    Your email for commits. Tip: GitHub -> Settings -> Emails shows a private
    "noreply" address you can use instead of your real one.
.PARAMETER Message
    Commit message (default "Update protocol emulator").
.PARAMETER Global
    Set name/email in your global git config instead of only for this repository.
.PARAMETER Push
    Push to GitHub after committing.
#>
param(
    [string]$Name = "",
    [string]$Email = "",
    [string]$Message = "Update protocol emulator",
    [switch]$Global,
    [switch]$Push
)

$ExpectedRemote = "KiyotakaAyanokouji280/protocol_emulator"
$ExecutableFiles = @("synth/area.sh", "synth/netlist.sh", "verif/run_all.py",
                     ".devcontainer/copy_tt_support_tools.sh")

function Fail([string]$msg) {
    Write-Host ""
    Write-Host "ERROR: $msg" -ForegroundColor Red
    exit 1
}

function Step([string]$msg) {
    Write-Host ""
    Write-Host "==> $msg" -ForegroundColor Cyan
}

# Run git, print its output, stop on failure.
function Git-Run {
    & git @args
    if ($LASTEXITCODE -ne 0) { Fail "git $($args -join ' ') failed (exit code $LASTEXITCODE)" }
}

# Run git and return its trimmed output (stdout + stderr), without stopping.
# Each line is converted with "$_" rather than Out-String: Out-String formats
# stderr as PowerShell error records wrapped at the console width, which would
# split long paths (such as the safe.directory suggestion) across lines.
function Git-Out {
    $lines = & git @args 2>&1 | ForEach-Object { "$_" }
    return (($lines -join "`n").Trim())
}

# Run git and return stdout only (warnings on stderr are dropped).
function Git-Stdout {
    $lines = & git @args 2>$null | ForEach-Object { "$_" }
    return (($lines -join "`n").Trim())
}

# Read one git config value. stdout only: git prints warnings (for example
# "safe.directory '.\' not absolute" from an odd global config) on stderr, and
# those must not end up inside the value.
function Git-Value([string]$key) {
    $v = & git config --get $key 2>$null
    if ($LASTEXITCODE -ne 0 -or $null -eq $v) { return "" }
    return ((@($v) | Select-Object -Last 1).ToString().Trim())
}

# ---------------------------------------------------------------- 1. checks
Step "Checking git and the repository"
if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    Fail "git was not found. Install Git for Windows from https://git-scm.com/download/win"
}
Write-Host (Git-Out --version)

$repo = $PSScriptRoot
if (-not $repo) { $repo = (Get-Location).Path }
Set-Location -LiteralPath $repo
Write-Host "Repository folder: $repo"
if (-not (Test-Path -LiteralPath (Join-Path $repo ".git"))) {
    Fail "No .git folder here. Run this script from the protocol_emulator folder."
}

# ---------------------------------------------------------------- 2. safe.directory
Step "Allowing git to use this folder (safe.directory)"
$status = Git-Out status --porcelain
if ($status -match "dubious ownership") {
    # Take the path from git's own suggestion line ("git config --global --add
    # safe.directory '<path>'"), not from warnings that also mention safe.directory.
    if ($status -match "--add safe\.directory '([^']+)'") {
        $safe = ($Matches[1] -replace '\s', '')
        Write-Host "Adding safe.directory: $safe"
        Git-Run config --global --add safe.directory $safe
    } else {
        Fail "git reports dubious ownership but no safe.directory suggestion was found:`n$status"
    }
    $status = Git-Out status --porcelain
    if ($status -match "dubious ownership") { Fail "still blocked by dubious ownership:`n$status" }
} else {
    Write-Host "OK (no exception needed)"
}
if ($status -match "safe\.directory '([^']*)' not absolute") {
    Write-Host ("Note: your global git config has an invalid safe.directory entry '" + $Matches[1] +
        "', so git prints a warning on every command. It is harmless. To remove it, run:") -ForegroundColor Yellow
    Write-Host "    git config --global --edit      (then delete the line: directory = $($Matches[1]))" -ForegroundColor Yellow
}

$remote = Git-Stdout remote get-url origin
Write-Host "origin = $remote"
if ($remote -notmatch [regex]::Escape($ExpectedRemote)) {
    Fail "origin is not github.com/$ExpectedRemote. Refusing to continue."
}

# ---------------------------------------------------------------- 3. identity
Step "Setting your git identity"
$scope = "--local"
if ($Global) { $scope = "--global" }
if (-not $Name)  { $Name  = Git-Value user.name }
if (-not $Email) { $Email = Git-Value user.email }
if (-not $Name)  { $Name  = Read-Host "Your name for commits" }
if (-not $Email) { $Email = Read-Host "Your email for commits (GitHub noreply address is fine)" }
# tolerate stray spaces, quotes or <...> around a pasted address
$Name  = $Name.Trim().Trim('"', "'")
$Email = $Email.Trim().Trim('"', "'", '<', '>', ' ')
if (-not $Name) { Fail "name is empty" }
if ($Email -notmatch "^[^@\s]+@[^@\s]+\.[^@\s]+$") {
    Fail "the email value '$Email' does not look like an email address. Pass it explicitly: -Email you@example.com"
}
Git-Run config $scope user.name $Name
Git-Run config $scope user.email $Email
Write-Host "user.name  = $(Git-Value user.name)"
Write-Host "user.email = $(Git-Value user.email)"

# ---------------------------------------------------------------- 4. line endings
Step "Keeping LF line endings"
Git-Run config --local core.autocrlf false
Write-Host "core.autocrlf = false (repository only); .gitattributes enforces LF"

# ---------------------------------------------------------------- 5. commit
Step "Staging and committing"
Git-Run add -A
foreach ($f in $ExecutableFiles) {
    if (Test-Path -LiteralPath (Join-Path $repo $f)) {
        Git-Run update-index --chmod=+x -- $f
    }
}
& git diff --cached --quiet
if ($LASTEXITCODE -eq 0) {
    Write-Host "Nothing new to commit."
} else {
    $n = (Git-Stdout diff --cached --name-only) -split "`n" | Where-Object { $_ -ne "" }
    Write-Host "$($n.Count) files staged."
    Git-Run commit -q -m $Message -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
    Write-Host "Committed:"
}
Git-Run log --oneline -n 3
$big = Git-Stdout ls-files -s -- $ExecutableFiles
Write-Host "Executable bits:"
Write-Host $big

# ---------------------------------------------------------------- 6. push
if (-not $Push) {
    Step "Done (not pushed)"
    Write-Host "Review the commit above, then run:"
    Write-Host "    powershell -ExecutionPolicy Bypass -File .\publish.ps1 -Push" -ForegroundColor Yellow
    exit 0
}

Step "Pushing to GitHub (a browser window may open to sign in)"
& git push -u origin main
if ($LASTEXITCODE -ne 0) {
    Write-Host ""
    Write-Host "Push failed. Common causes:" -ForegroundColor Yellow
    Write-Host " - Sign-in was cancelled: run the script again with -Push."
    Write-Host " - 'refusing to allow ... workflow': the login lacks the 'workflow' scope."
    Write-Host "   Run:  git credential-manager github logout   then push again."
    Write-Host " - 'non-fast-forward': the GitHub repo changed online. Run: git pull --rebase origin main"
    exit 1
}

Step "Pushed. Next steps on github.com/$ExpectedRemote"
Write-Host " 1. Settings -> Pages -> Build and deployment -> Source: GitHub Actions"
Write-Host " 2. Actions tab: watch 'test', 'docs' and 'gds' (gds = first real hardening run)"
