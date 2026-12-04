# Build Box3D statically (static CRT /MT) and copy box3d.lib into linked-libs/windows-x64.
# Needs git, cmake and Visual Studio with the C++ workload; CMake's Visual Studio generator finds MSVC itself.
# BOX3D_REV picks the upstream commit; the binding is written against the default one (keep in sync with build-box3d.sh).
# BOX3D_DOUBLE=1 builds the double precision (large world) library: the project using it must
# enable the BOX3D_DOUBLE_PRECISION feature.
$ErrorActionPreference = 'Stop'

$rev   = if ($env:BOX3D_REV)  { $env:BOX3D_REV }  else { 'c49bcc63b0a4adabab43042cdcafd6cf9d5cedf3' }
$root  = Split-Path -Parent $PSScriptRoot
$work  = if ($env:BOX3D_WORK) { $env:BOX3D_WORK } else { Join-Path $root 'box3d-build' }
$plat  = 'windows-x64'
$prec  = if ($env:BOX3D_DOUBLE -eq '1') { 'double' } else { 'single' }
$src   = Join-Path $work 'src'
$build = Join-Path $work "build-$plat-$prec"

function Invoke-Native([string]$exe, [string[]]$arguments) {
	& $exe @arguments
	if ($LASTEXITCODE -ne 0) { throw "$exe $($arguments -join ' ') failed with exit code $LASTEXITCODE" }
}

if (-not (Test-Path (Join-Path $src '.git'))) {
	New-Item -ItemType Directory -Force -Path $work | Out-Null
	Invoke-Native git @('clone', '--quiet', 'https://github.com/erincatto/box3d.git', $src)
}
# Best effort, like the shell script: the rev may already be present locally.
try { & git -C $src fetch --quiet origin $rev 2>&1 | Out-Null } catch { }
Invoke-Native git @('-C', $src, '-c', 'advice.detachedHead=false', 'checkout', '--quiet', $rev)

Invoke-Native cmake @(
	'-S', $src, '-B', $build,
	'-DBUILD_SHARED_LIBS=OFF',
	'-DCMAKE_MSVC_RUNTIME_LIBRARY=MultiThreaded',
	'-DBOX3D_SAMPLES=OFF', '-DBOX3D_UNIT_TESTS=OFF', '-DBOX3D_BENCHMARKS=OFF',
	'-DBOX3D_VALIDATE=OFF', "-DBOX3D_DOUBLE_PRECISION=$(if ($prec -eq 'double') { 'ON' } else { 'OFF' })"
)
Invoke-Native cmake @('--build', $build, '--config', 'Release', '--parallel')

$lib = Get-ChildItem -Path $build -Recurse -Filter 'box3d.lib' | Select-Object -First 1
if (-not $lib) { throw "box3d.lib not found under $build" }
$dest = Join-Path $root "linked-libs/$plat"
New-Item -ItemType Directory -Force -Path $dest | Out-Null
Copy-Item -Force $lib.FullName (Join-Path $dest 'box3d.lib')
Write-Host "$prec precision:"
Get-Item (Join-Path $dest 'box3d.lib')
