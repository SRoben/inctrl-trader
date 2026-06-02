$uri = "http://127.0.0.1:8000/audit/test"

$headers = @{
    "X-Correlation-ID" = "manual-step-3-test"
}

$body = @{
    event_type   = "system.test"
    event_source = "manual"
    payload_json = @{
        message = "step 3 audit test"
    }
} | ConvertTo-Json -Depth 3

$response = Invoke-WebRequest `
    -Uri $uri `
    -Method POST `
    -Headers $headers `
    -ContentType "application/json" `
    -Body $body

Write-Host "Status Code: $($response.StatusCode)"
Write-Host ""
Write-Host "Headers:"
foreach ($key in $response.Headers.Keys) {
    Write-Host "  ${key}: $($response.Headers[$key])"
}
Write-Host ""
Write-Host "Body:"
Write-Host $response.Content
