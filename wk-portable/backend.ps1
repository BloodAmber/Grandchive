$env:Path="$b\tools\mingw64\bin;$env:Path"
$env:CPATH="$b\tools\include"
$env:CGO_CFLAGS="-Wno-deprecated-declarations -std=gnu17"
$env:CC="$b\tools\mingw64\bin\gcc.exe -no-canonical-prefixes -B$b\tools\mingw64\lib\gcc\x86_64-w64-mingw32\16.2.0\ -B$b\tools\mingw64\x86_64-w64-mingw32\lib\"
$env:CXX="$b\tools\mingw64\bin\g++.exe -no-canonical-prefixes"
$env:GOFLAGS="-buildvcs=false"
gcc --version | Select-Object -First 1
if (-not $env:WK_BUILD_TARGET) { $env:WK_BUILD_TARGET="$b\release\Grandchive\app\Grandchive-service.exe" }
Set-Location $src
if ($env:WK_SYNC_TEST -eq "1") {
    $env:JIEBA_DICT_DIR="$b\release\Grandchive\app\dict"
    go test -trimpath -mod=readonly -tags sqlite_fts5 -count=1 -v -run 'TestPortableWorkspace|TestDelGraphReadsBatchOutcomes' ./internal/portablefs ./internal/application/repository/retriever/neo4j
    if($LASTEXITCODE){throw "Workspace shell test failed"}
    return
}
go build -mod=readonly -tags sqlite_fts5 -trimpath -ldflags="-w -s -X github.com/Tencent/WeKnora/internal/handler.Edition=lite -X github.com/Tencent/WeKnora/internal/handler.Version=0.9.3 -X github.com/Tencent/WeKnora/internal/handler.CommitID=f2a2462 -X google.golang.org/protobuf/reflect/protoregistry.conflictPolicy=warn" -o "$env:WK_BUILD_TARGET" ./cmd/server 2> "$b/compile.log"
if($LASTEXITCODE){throw "See compile.log"}
Get-Content "$b/compile.log" -Tail 15
Get-Item "$env:WK_BUILD_TARGET" -ErrorAction SilentlyContinue | Format-Table Name,Length
