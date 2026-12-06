<#
.SYNOPSIS
    C30 查询历史持久化冒烟脚本。

.DESCRIPTION
    验证一条完整链路：查询自动入档 → 列表 → 详情快照 → 未知 id 404 → 清空。
    用于确认「刷新后仍能回看」所依赖的接口与字段都在。

    退出码：
        0 全部通过
        1 存在契约违约（或后端关闭了 HISTORY_ENABLED）
        3 后端不可达

.PARAMETER BaseUrl
    后端地址，默认 http://127.0.0.1:8000

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File docs/demo/c30-history-smoke.ps1
#>
[CmdletBinding()]
param(
    [string]$BaseUrl = "http://127.0.0.1:8000"
)

$ErrorActionPreference = "Stop"

$script:Checks = 0
$script:Failures = [System.Collections.Generic.List[string]]::new()

function Add-Check {
    param([string]$Name, [bool]$Condition, [string]$Detail = "")
    $script:Checks += 1
    if ($Condition) {
        Write-Host ("PASS  " + $Name) -ForegroundColor Green
    } else {
        $message = $Name
        if ($Detail) { $message = $message + " :: " + $Detail }
        $script:Failures.Add($message)
        Write-Host ("FAIL  " + $message) -ForegroundColor Red
    }
}

function Invoke-Api {
    param([string]$Method, [string]$Path, [object]$Body)

    $uri = $BaseUrl.TrimEnd("/") + $Path
    $request = [System.Net.HttpWebRequest]::Create($uri)
    $request.Method = $Method
    $request.Timeout = 120000
    $request.ReadWriteTimeout = 120000
    $request.Accept = "application/json"
    $request.UserAgent = "c30-history-smoke"

    if ($null -ne $Body) {
        # 显式按 UTF-8 字节发送，避免 Windows PowerShell 5.1 的中文编码问题。
        $json = $Body | ConvertTo-Json -Depth 6 -Compress
        $bytes = [System.Text.Encoding]::UTF8.GetBytes($json)
        $request.ContentType = "application/json; charset=utf-8"
        $request.ContentLength = $bytes.Length
        $stream = $request.GetRequestStream()
        try { $stream.Write($bytes, 0, $bytes.Length) } finally { $stream.Close() }
    }

    try {
        $response = $request.GetResponse()
        try {
            $reader = New-Object System.IO.StreamReader(
                $response.GetResponseStream(), [System.Text.Encoding]::UTF8)
            try { $text = $reader.ReadToEnd() } finally { $reader.Dispose() }
            return [pscustomobject]@{ Status = [int]$response.StatusCode; Text = $text }
        } finally {
            $response.Close()
        }
    } catch [System.Net.WebException] {
        # 404/422/500 走这里：HttpWebRequest 把非 2xx 当异常抛出，状态码仍在 Response 上。
        $webResponse = $_.Exception.Response
        if ($null -eq $webResponse) { throw }
        $status = [int]$webResponse.StatusCode
        $reader = New-Object System.IO.StreamReader(
            $webResponse.GetResponseStream(), [System.Text.Encoding]::UTF8)
        try { $text = $reader.ReadToEnd() } finally { $reader.Dispose() }
        $webResponse.Close()
        return [pscustomobject]@{ Status = $status; Text = $text }
    }
}

# --- 0. 连通性 ---------------------------------------------------------------
try {
    $health = Invoke-Api -Method "GET" -Path "/health"
} catch {
    Write-Host ("无法连接 " + $BaseUrl + " —— " + $_.Exception.Message) -ForegroundColor Red
    exit 3
}

if ($health.Status -ne 200) {
    Write-Host ("后端不可用，/health 返回 " + $health.Status) -ForegroundColor Red
    exit 3
}

$healthBody = $health.Text | ConvertFrom-Json
if ($healthBody.history_enabled -ne $true) {
    Write-Host "后端报告 history_enabled=false：请确认没有设置 HISTORY_ENABLED=false，再重跑。" -ForegroundColor Yellow
    exit 1
}

# --- 1. 查询自动入档 ---------------------------------------------------------
$question = "列出研发部所有员工的姓名、职位和入职日期"
$query = Invoke-Api -Method "POST" -Path "/api/query" -Body @{
    question      = $question
    mock_scenario = "normal_query"
}
$queryBody = $query.Text | ConvertFrom-Json

Add-Check "查询返回 200" ($query.Status -eq 200) ("status=" + $query.Status)
Add-Check "查询业务成功" ($queryBody.status -eq "success") ("status=" + $queryBody.status)

# --- 2. 历史列表 -------------------------------------------------------------
$list = Invoke-Api -Method "GET" -Path "/api/history?limit=5"
$listBody = $list.Text | ConvertFrom-Json
$items = @($listBody.items)

Add-Check "历史列表返回 200" ($list.Status -eq 200) ("status=" + $list.Status)
Add-Check "历史已启用" ($listBody.enabled -eq $true)
Add-Check "历史至少 1 条" ($items.Count -ge 1) ("count=" + $items.Count)

$record = $items[0]
Add-Check "最新记录的 id 非空" (-not [string]::IsNullOrWhiteSpace($record.id))
Add-Check "记录 id 不等于 trace_id" ($record.id -ne $record.trace_id) ("id=" + $record.id)
Add-Check "记录问题与查询一致" ($record.question -eq $question)
Add-Check "记录状态 success" ($record.status -eq "success") ("status=" + $record.status)
Add-Check "记录 row_count=3" ([int]$record.row_count -eq 3) ("row_count=" + $record.row_count)

# --- 3. 详情快照（回看的依据） -----------------------------------------------
$detail = Invoke-Api -Method "GET" -Path ("/api/history/" + $record.id)
$detailBody = $detail.Text | ConvertFrom-Json

Add-Check "详情返回 200" ($detail.Status -eq 200) ("status=" + $detail.Status)
Add-Check "快照列与当次查询一致" `
    (($detailBody.response.data.columns -join ",") -eq ($queryBody.data.columns -join ","))
Add-Check "快照行数与当次查询一致" `
    (@($detailBody.response.data.rows).Count -eq @($queryBody.data.rows).Count)
Add-Check "快照 trace 非空" (@($detailBody.response.trace).Count -ge 3) `
    ("trace=" + @($detailBody.response.trace).Count)
Add-Check "详情保留了原始请求" ($detailBody.request.question -eq $question)

# --- 4. 未知 id --------------------------------------------------------------
$missing = Invoke-Api -Method "GET" -Path "/api/history/not-a-record"
Add-Check "未知 id 返回 404" ($missing.Status -eq 404) ("status=" + $missing.Status)

# --- 5. 清空 -----------------------------------------------------------------
$cleared = Invoke-Api -Method "DELETE" -Path "/api/history"
Add-Check "清空返回 204" ($cleared.Status -eq 204) ("status=" + $cleared.Status)

$after = Invoke-Api -Method "GET" -Path "/api/history"
$afterBody = $after.Text | ConvertFrom-Json
Add-Check "清空后列表为空" (@($afterBody.items).Count -eq 0) `
    ("count=" + @($afterBody.items).Count)

# --- 汇总 --------------------------------------------------------------------
if ($script:Failures.Count -eq 0) {
    Write-Host ""
    Write-Host ("PASS：" + $script:Checks + " 项断言全部通过") -ForegroundColor Green
    exit 0
}

Write-Host ""
Write-Host ("FAIL：共 " + $script:Checks + " 项断言，" + $script:Failures.Count + " 项失败") -ForegroundColor Red
$script:Failures | ForEach-Object { Write-Host ("  - " + $_) -ForegroundColor Red }
exit 1
