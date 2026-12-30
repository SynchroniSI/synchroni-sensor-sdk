#Requires -Version 7.3
# Run in an MSVC x64 developer environment with 7-Zip on PATH.
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$work = Join-Path $env:TEMP "synchroni-usb-$([guid]::NewGuid())"
$source = "$work\Source"
$stage = "$work\Drivers"
$helper = "$source\Synchroni-libusbK.cpp"

function Fetch-Input($file, $url, $hash) {
    curl.exe -fsSL --retry 3 --proto '=https' $url -o "$source\$file"
    if ((Get-FileHash "$source\$file").Hash -ne $hash) { throw "Hash mismatch: $file" }
    "$hash  $file" | Add-Content "$source\SHA256SUMS.txt"
}

New-Item -ItemType Directory -Path $source, $stage | Out-Null
# Compile the same snapshot of the helper that ships in Source.zip.
Copy-Item -LiteralPath $PSCommandPath, "$PSScriptRoot\Synchroni-libusbK.cpp" -Destination $source
Get-FileHash -LiteralPath $helper, "$source\build_windows_dongle.ps1" |
    ForEach-Object { "$($_.Hash)  $(Split-Path $_.Path -Leaf)" } |
    Set-Content "$source\SHA256SUMS.txt"
Fetch-Input libwdi.zip 'https://codeload.github.com/pbatard/libwdi/zip/9b23b82a2dd1cbffc16d46c212f92c6bf8c0c602' '215428454687ad3638ce3d0f58eea93d7981cdd75fc10713d45388667b64bca5'
Fetch-Input driver.7z 'https://github.com/mcuee/libusbk/releases/download/V3.1.0.0/libusbK-3.1.0.0-bin.7z' '38605d8d5a86f408a4b7bec60f6d4a096050eee72f89a63a8d5be125252d3fe7'
Fetch-Input driver-source.7z 'https://github.com/mcuee/libusbk/releases/download/V3.1.0.0/libusbK-3.1.0.0-src.7z' 'e10210802d234d2ba3ad233089bb4e94a3b9e1ec5d38fc887868d3c7a6e7d477'
Fetch-Input libusb-AUTHORS.txt 'https://raw.githubusercontent.com/libusb/libusb/v1.0.26/AUTHORS' 'f65aea37d2003ebc379321858883b90e9eebcb7e6f36580b90335ada8479fff3'
Expand-Archive "$source\libwdi.zip" "$work\libwdi"
7z x "$source\driver.7z" "-o$work\payload" -y
7z x "$source\driver-source.7z" "-o$work\license" -y
$driver = (Get-Item "$work\payload\*\bin").FullName
$wdi = (Get-Item "$work\libwdi\*\libwdi").FullName
Copy-Item "$work\license\*\license" "$source\libusbK" -Recurse
Copy-Item "$wdi\..\COPYING*" $source
Get-ChildItem "$driver\sys\amd64", "$driver\dll\amd64", "$driver\dll\x86" -File |
    Get-FileHash | ForEach-Object { "$($_.Hash)  $($_.Path.Substring($driver.Length + 1))" } |
    Set-Content "$source\payload-sha256.txt"

# Build only libusbK. The 3.1.0.0 redistributable includes WdfCoInstaller01009.dll.
Push-Location $wdi
try {
    @(
        '#define LIBUSBK_DIR "{0}"' -f $driver.Replace('\','/')
        '#define WDF_VER 1009'
        '#define OPT_M64'
        '#define ENABLE_LOGGING 1'
    ) | Set-Content config.h -Encoding ascii
    Set-Content build64.h '#define BUILD64' -Encoding ascii
    # libwdi formats the INF as %05d but its libusbK embedder omits the leading zero.
    # Keep the supplier's WdfCoInstaller01009.dll filename intact in both places.
    $files = Get-Content embedder_files.h -Raw
    $files.Replace('WdfCoInstaller" STR(WDF_VER)', 'WdfCoInstaller0" STR(WDF_VER)') |
        Set-Content embedder_files.h -Encoding ascii
    Copy-Item -Path config.h, build64.h, embedder_files.h -Destination $source

    $common = @('/nologo','/O2','/MT','/I.','/D_CRT_SECURE_NO_WARNINGS')
    $worker = '..\x64\Release\helper'
    New-Item -ItemType Directory -Path $worker -Force | Out-Null
    # libwdi provides its MSVC ssize_t in msvc/stdint.h. Prefer our local
    # libusbK-only config.h and keep the compatibility headers out of C++.
    $wdiFlags = $common + '/I..\msvc'
    cl.exe @wdiFlags installer.c "/Fe:$worker\installer_x64.exe" newdev.lib setupapi.lib advapi32.lib user32.lib shell32.lib ole32.lib cfgmgr32.lib
    cl.exe @wdiFlags embedder.c /Fe:embedder.exe
    .\embedder.exe embedded.h
    $sources = @('libwdi.c', 'libwdi_dlg.c', 'logging.c', 'pki.c', 'tokenizer.c', 'vid_data.c')
    $objects = $sources -replace '\.c$', '.obj'
    cl.exe @wdiFlags /D_LIB /c @sources
    lib.exe /nologo /out:libwdi.lib @objects
    $exe = "$stage\Synchroni-libusbK.exe"
    cl.exe @common /std:c++17 /EHsc "$helper" libwdi.lib cfgmgr32.lib setupapi.lib shell32.lib user32.lib gdi32.lib ole32.lib advapi32.lib newdev.lib ntdll.lib crypt32.lib wintrust.lib shlwapi.lib version.lib comctl32.lib /Fe:$exe
    # No command-line arguments must exit before UAC or device enumeration.
    $probe = Start-Process -FilePath $exe -Wait -PassThru -NoNewWindow
    if ($probe.ExitCode -ne 87) { throw "Unexpected exit from USB helper: $($probe.ExitCode)" }
    Copy-Item -Path libwdi.lib, "$worker\installer_x64.exe" -Destination $source
} finally {
    Pop-Location
}
Get-FileHash $exe
Compress-Archive "$source\*" "$stage\Source.zip"
Write-Host "Unsigned USB helper and source archive: $stage"
