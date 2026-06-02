$ErrorActionPreference = "Stop"

$baseUrl = "http://127.0.0.1:8000"
$headers = @{
    "X-Correlation-ID" = "manual-paper-core-test"
}

function Invoke-Api {
    param(
        [string]$Method,
        [string]$Path,
        [object]$Body = $null
    )

    $params = @{
        Uri             = "$baseUrl$Path"
        Method          = $Method
        Headers         = $headers
        UseBasicParsing = $true
    }

    if ($null -ne $Body) {
        $params.ContentType = "application/json"
        $params.Body = ($Body | ConvertTo-Json -Depth 5)
    }

    try {
        return Invoke-WebRequest @params
    }
    catch {
        $response = $_.Exception.Response
        if ($null -ne $response) {
            $reader = New-Object System.IO.StreamReader($response.GetResponseStream())
            $body = $reader.ReadToEnd()
            Write-Host "Request failed: $Method $Path"
            Write-Host "Status:" ([int]$response.StatusCode)
            Write-Host "Body:" $body
        }
        throw
    }
}

Write-Host "GET /health/ping"
$r = Invoke-Api -Method GET -Path "/health/ping"
Write-Host "Status:" $r.StatusCode
Write-Host $r.Content
Write-Host ""

Write-Host "GET /assets/universe"
$r = Invoke-Api -Method GET -Path "/assets/universe"
Write-Host "Status:" $r.StatusCode
Write-Host $r.Content
Write-Host ""

Write-Host "GET /exchange/bitvavo/time"
$r = Invoke-Api -Method GET -Path "/exchange/bitvavo/time"
Write-Host "Status:" $r.StatusCode
Write-Host $r.Content
Write-Host ""

Write-Host "POST /market/harvest/run"
$r = Invoke-Api -Method POST -Path "/market/harvest/run"
Write-Host "Status:" $r.StatusCode
Write-Host $r.Content
Write-Host ""

Write-Host "POST /paper/run-once"
$r = Invoke-Api -Method POST -Path "/paper/run-once"
Write-Host "Status:" $r.StatusCode
Write-Host $r.Content
Write-Host ""

Write-Host "GET /paper/portfolio"
$r = Invoke-Api -Method GET -Path "/paper/portfolio"
Write-Host "Status:" $r.StatusCode
Write-Host $r.Content
Write-Host ""

Write-Host "GET /risk/status"
$r = Invoke-Api -Method GET -Path "/risk/status"
Write-Host "Status:" $r.StatusCode
Write-Host $r.Content
