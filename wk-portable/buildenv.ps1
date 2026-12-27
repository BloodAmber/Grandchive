$b=$PWD.Path
$src=(Resolve-Path ../wk-review).Path
$pkg="$b\WeKnora"
$env:TEMP="$b\temp"
$env:TMP=$env:TEMP
$env:TMPDIR=$env:TEMP
$env:GOENV="off"
$env:GOPATH="$b\cache\gopath"
$env:GOCACHE="$b\cache\gobuild"
$env:GOTELEMETRY="off"
$env:USERPROFILE="$b\cache\profile"
$env:HOME=$env:USERPROFILE
$env:APPDATA="$b\cache\appdata"
$env:LOCALAPPDATA="$b\cache\local"
$env:CGO_ENABLED='1'
$env:CGO_CFLAGS='-Wno-deprecated-declarations'
$env:GOMAXPROCS="6"
$env:PATH="$b\tools\go\bin;$env:PATH"
$env:GOPROXY="https://proxy.golang.org,https://goproxy.cn,direct"
$env:NPM_CONFIG_CACHE="$b\cache\npm"
$env:NPM_CONFIG_UPDATE_NOTIFIER="false"
$env:PIP_CACHE_DIR="$b\cache\pip"
$env:PIP_DISABLE_PIP_VERSION_CHECK="1"
$env:PYTHONDONTWRITEBYTECODE="1"
$env:PYTHONUTF8="1"
$env:DOTNET_CLI_HOME="$b\cache\dotnet"
$env:DOTNET_CLI_TELEMETRY_OPTOUT="1"
$env:UV_CACHE_DIR="$b\cache\uv"
$env:UV_PYTHON_INSTALL_DIR="$b\cache\uvpy"
function Get-BundleResource($url, $out) {
 curl.exe --fail --retry 3 --retry-delay 2 --connect-timeout 15 -sSL "$url" -o "$b\cache\$out"
 if($LASTEXITCODE -ne 0){throw "Could not download $out"}
 Get-Item "$b\cache\$out" | Select-Object Name,Length
}
