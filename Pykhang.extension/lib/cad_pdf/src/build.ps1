param([string]$RevitDir = 'C:\Program Files\Autodesk\Revit 2025')
$ErrorActionPreference = 'Stop'
$sdk = 'C:\Program Files\dotnet\dotnet.exe'
if (-not (Test-Path -LiteralPath $sdk)) { throw '.NET 8 SDK is required to rebuild.' }
& $sdk build (Join-Path $PSScriptRoot 'Pykhang.CadPdf.csproj') -c Release "-p:RevitDir=$RevitDir" --nologo
if ($LASTEXITCODE -ne 0) { throw 'CAD/PDF build failed.' }
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'bin\Release\net8.0-windows\Pykhang.CadPdf.Core.dll') -Destination (Join-Path $PSScriptRoot '..\Pykhang.CadPdf.Core.dll') -Force
