$port = 8002
$conns = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
if ($conns) {
    foreach ($c in $conns) {
        $procId = $c.OwningProcess
        Write-Host "Stopping PID=$procId listening on $port"
        Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
    }
    Start-Sleep -Seconds 2
    Write-Host "Old process stopped."
} else {
    Write-Host "No listener on $port"
}

Write-Host "Starting backend on $port..."
# 用绝对路径指定解释器：PATH 第一位的 python 现在是无项目依赖的 workbuddy Python，会启动即退
Start-Process -FilePath "C:\Users\Administrator\AppData\Local\Programs\Python\Python313\python.exe" -ArgumentList "main.py" -WorkingDirectory "c:\Users\Administrator\Desktop\AI\AIBXHS\backend" -WindowStyle Hidden
Start-Sleep -Seconds 6
$health = (Invoke-WebRequest -Uri "http://localhost:$port/api/health" -UseBasicParsing -TimeoutSec 5).StatusCode
Write-Host "Health check status: $health"
