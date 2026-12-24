param([string]$RevitDir = 'C:\Program Files\Autodesk\Revit 2025')

$ErrorActionPreference = 'Stop'
dotnet build (Join-Path $PSScriptRoot 'Pykhang.AutoTag.csproj') -c Release "-p:RevitDir=$RevitDir" `
    --nologo -consoleloggerparameters:ErrorsOnly
if ($LASTEXITCODE -ne 0) { throw 'AutoTag MEP build failed.' }
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'bin\Release\net8.0-windows\Pykhang.AutoTag.Core.dll') `
    -Destination (Join-Path $PSScriptRoot '..\Pykhang.AutoTag.Core.dll') -Force
