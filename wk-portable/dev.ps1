param([ValidateSet("check","test-workspace","launcher","backend","web","embedding","qwen","package")][string]$Task="check")
# Run in a separate PowerShell process. Keep compilers, build output and caches in this tree.
$base=(Resolve-Path -LiteralPath $PSScriptRoot).Path
$drive=$null
if ($Task -eq "test-workspace") { $env:WK_TEST_TMP=Join-Path $base 'temp' }
if($Task -in "test-workspace","launcher","backend","web","embedding","qwen"){
    $drive=@("W:","X:","Y:","Z:") | Where-Object {!(Test-Path "$_\")} | Select-Object -First 1
    if(!$drive){throw "No free build drive letter."}
    subst.exe $drive (Split-Path $base -Parent)
    if($LASTEXITCODE){throw "Cannot map the build directory."}
    $base=Join-Path "$drive\" (Split-Path $base -Leaf)
}
Push-Location $base
try{
    . ./buildenv.ps1
    $dst=Join-Path $b 'release\Grandchive'
    if(!(Test-Path -LiteralPath "$dst\app\docreader\parser\winconvert.py")){throw "Portable tree missing"}
    switch($Task){
        "check" {
            go version
            & ./tools/mingw64/bin/gcc.exe --version | Select-Object -First 1
            & "$dst\runtime\python\python.exe" -B -X utf8 -c "import ast,pathlib;fs=list(pathlib.Path('release/Grandchive/app').rglob('*.py'));[ast.parse(p.read_text('utf-8-sig')) for p in fs];print('DocReader Python files:',len(fs))"
            if($LASTEXITCODE){throw "Parser check failed"}
            foreach($item in 'start.go','tray_windows.go','launcher.rc','launcher.ico','tray.ico','branding/tray-A.svg','tools/include/sqlite3.h','release/Grandchive/Grandchive.exe','release/Grandchive/app/Grandchive-service.exe','release/Grandchive/app/web/index.html','release/Grandchive/app/web/favicon.ico','release/Grandchive/app/web/apple-touch-icon.png','branding/Grandchive.svg','branding/generate.py','../wk-review/go.mod','../wk-review/frontend/package-lock.json'){if(!(Test-Path -LiteralPath $item)){throw $item}}
        }
        "test-workspace" {
            $env:WK_SYNC_TEST="1"
            . ./backend.ps1
        }
        "launcher" {
            $env:CGO_ENABLED="0"
            $env:GO111MODULE="off"
            $env:PATH="$b\tools\mingw64\bin;$env:PATH"
            windres.exe -i launcher.rc -O coff -o launcher_windows_amd64.syso
            if($LASTEXITCODE){throw "Launcher resource build failed"}
            go build -trimpath -ldflags="-s -w -H=windowsgui" -o "$dst\Grandchive.exe" .
            if($LASTEXITCODE){throw "Launcher build failed"}
        }
        "backend" {
            $env:WK_BUILD_TARGET="$dst\app\Grandchive-service.exe"
            . ./backend.ps1
        }
        "web" {
            Set-Location "$src\frontend"
            $env:NODE_OPTIONS="--max-old-space-size=4500"
            $env:VITE_WEKNORA_PORTABLE="1"
            $env:VITE_GRANDCHIVE_VERSION=(Get-Content -LiteralPath "$b\VERSION" -Raw).Trim()
            $env:VITE_FRONTEND_COMMIT="f2a2462"
            $env:WEKNORA_COPY_PDFJS_IN_POWERSHELL="1"
            if($env:WK_REUSE_NODE -ne '1' -or !(Test-Path ./node_modules/vite/bin/vite.js)){
                npm.cmd ci --no-audit --no-fund --ignore-scripts --prefer-offline
                if($LASTEXITCODE){throw "npm ci failed"}
            }
            # Vite indexes inline HTML by absolute path. Keep its working
            # directory consistent with the real paths returned by Rollup.
            Set-Location (Join-Path (Split-Path $PSScriptRoot -Parent) 'wk-review\frontend')
            node.exe .\node_modules\vite\bin\vite.js build
            if($LASTEXITCODE){throw "Frontend build failed ($LASTEXITCODE)"}
            New-Item -ItemType Directory -Path dist\pdfjs -Force -ErrorAction Stop | Out-Null
            foreach($dir in 'cmaps','standard_fonts','wasm'){
                Copy-Item -LiteralPath "node_modules\pdfjs-dist\$dir" -Destination dist\pdfjs -Recurse -ErrorAction Stop
            }
            foreach($asset in 'cmaps\Adobe-GB1-UCS2.bcmap','standard_fonts\LiberationSans-Regular.ttf','wasm\jbig2.wasm'){
                if(!(Test-Path -LiteralPath "dist\pdfjs\$asset" -PathType Leaf)){throw "Missing PDF.js asset $asset"}
            }
            if(Test-Path "$dst\app\web"){
                $save="$b\temp\web-$(Get-Date -Format 'yyyyMMddHHmmss')"
                if(!(Test-Path "$dst\app\web\index.html") -or (Test-Path $save)){throw "Check web output"}
                $source=(Resolve-Path -LiteralPath "$dst\app\web").Path
                if($source -ne (Join-Path $base 'release\Grandchive\app\web')){throw "Check path"}
                Move-Item -LiteralPath $source -Destination $save -ErrorAction Stop
            }
            Copy-Item -LiteralPath dist -Destination "$dst\app\web" -Recurse -ErrorAction Stop
        }
        "qwen" {
            $env:PATH="$b\tools\mingw64\bin;$env:PATH"
            python.exe -B -X utf8 embedding\build_cpu.py
            if($LASTEXITCODE){throw "Qwen CPU/Vulkan build failed"}
        }
        "embedding" {
            $env:PATH="$b\tools\mingw64\bin;$env:PATH"
            python.exe -B -X utf8 embedding\build_gte.py
            if($LASTEXITCODE){throw "GTE export failed"}
            python.exe -B -X utf8 embedding\build_cpu.py
            if($LASTEXITCODE){throw "Qwen worker build failed"}
        }
        "package" {
            if(Test-Path "$dst\data\keys.json"){throw "Package only a clean development copy, not a used instance."}
            python.exe -B -X utf8 -u finalzip.py make test
            if($LASTEXITCODE){throw "Package verification failed"}
        }
    }
}finally{
    Pop-Location
    if($drive){subst.exe $drive /D}
}
