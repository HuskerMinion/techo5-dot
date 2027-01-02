<#
.SYNOPSIS
  Build and publish a TECHO5 Dot release: the signed manifest a Dot's updater reads, the Dot daemon,
  and the root filesystem it installs into its spare slot.

.DESCRIPTION
  The Dot's daemon follows this repository's releases (TECHO5 echod internal/update/releases_dot.go),
  separate from the Echo Show's, so a Dot release never becomes the Show's latest.

  Built from the TECHO5 worktree on its dot/mic-average branch with -tags dot:
    echod-arm-dot                     the daemon (also what a Fire OS Dot would take as a binary update)
    techo5-dot-rootfs-<version>.tar.gz  the whole root filesystem for a slot (tools/linux/build-dot-rootfs.py)
    techo5-dot-kernel-bt.zImage-dtb   the Echo Dot 2's kernel rebuilt with Bluetooth (GPL-2.0)
    techo5-dot-kernel-bt-radar.zImage-dtb  the Echo 2nd gen's (radar), the same way (GPL-2.0)
    techo5-dot-kernel-61-radar.zImage-dtb  the Echo 2nd gen's Linux 6.1 kernel, LibreEcho's with our
                                      config (tools/linux/build-kernel-61.sh; GPL-2.0), taken only when
                                      asked for (install-dot.py / update-boot.py --linux-61)
    techo5-dot-kernel-61-radar-source.tar.xz  its complete source: LibreEcho-Linux at the pinned commit,
                                      the fragment and the script (build-kernel-61.sh --source-tarball)
    echod-arm-donut                   the Echo Dot 3rd gen's daemon (-tags dot,donut), which the Echo
                                      Input (cupcake) runs too
    techo5-donut-rootfs-<version>.tar.gz  its root filesystem (build-dot-rootfs.py --board donut), with
                                      the Bluetooth stack its stock kernel lacks as modules (GPL-2.0)
    techo5-donut-bt-modules-source.tar.xz  the complete source of those modules (build-bt-modules.sh)
    techo5-crumpet-bt-modules-source.tar.xz  the complete source of the ones in it for the 2019 Echo Dot 3rd
                                      gen's 32-bit kernel (build-crumpet-bt-modules.sh)
    echod-arm-pascal                  the Echo 3rd gen's daemon (-tags dot,donut,pascal)
    techo5-pascal-rootfs-<version>.tar.gz  its root filesystem (build-dot-rootfs.py --board pascal): the Dot 3's with
                                      that daemon and the 2019 Dot 3's Bluetooth modules. Its installer needs
                                      nothing else from a release but the rescue packages
    echod-arm-cannoli                 the Echo Dot 5th gen's daemon (-tags dot,cannoli)
    techo5-cannoli-rootfs-<version>.tar.gz  its root filesystem (build-dot-rootfs.py --board cannoli), with
                                      the Bluetooth stack for its stock 5.4.86 kernel as modules (GPL-2.0)
                                      and cannoli_hwfixup.ko for the installer (GPL-2.0)
    techo5-cannoli-bt-modules-source.tar.xz  the complete source of those modules (build-cannoli-bt-modules.sh)
    echod-arm-brownie                 the Echo Dot 4th gen's daemon (-tags dot,cannoli,brownie)
    techo5-brownie-rootfs-<version>.tar.gz  its root filesystem (build-dot-rootfs.py --board brownie), with
                                      the Bluetooth stack its stock 4.9.77 kernel lacks as modules (GPL-2.0;
                                      its Wi-Fi/Bluetooth driver and firmware stay on each unit)
    techo5-brownie-bt-modules-source.tar.xz  the complete source of those modules (build-brownie-bt-modules.sh)
    echod-arm64-brownie               the Echo Dot 4th gen's daemon on Linux 6.18 (the same tags, arm64)
    techo5-brownie618-rootfs-<version>.sqfs  its root filesystem there, a SquashFS image
                                      (build-dot-rootfs.py --board brownie618, then mkimage-brownie618.py)
    techo5-boot-brownie618-<version>.fit  its Linux 6.18 kernel and ramdisk for boot_b, built from
                                      tools/linux/mt8512/kernel in TECHO5 (GPL-2.0)
    linux-6.18.56-techo5-mt8512-source.tar.xz  the complete source of that kernel
    techo5-cannoli-files-<version>.pack and .idx.gz, techo5-brownie-files-<version>.pack and .idx.gz,
    techo5-donut-files-<version>.pack and .idx.gz, techo5-pascal-files-<version>.pack and .idx.gz
                                      the Echo Dot 5th, 4th and 3rd gen and Echo 3rd gen root filesystems again as per-file packs
                                      and their indexes (TECHO5 cmd/mkpack), so a unit fetches only the
                                      files that changed; the manifest names them with the tarballs
    echod-arm-laser                   the Echo 4th gen's daemon (-tags dot,cannoli,brownie,laser)
    techo5-laser-rootfs-<version>.tar.gz  its root filesystem (build-dot-rootfs.py --board laser), with
                                      the Echo Dot 4th gen's Bluetooth modules (its kernel takes the same)
    echod-arm64-churro                the Echo Pop 1st gen's daemon (-tags dot,cannoli,churro, arm64)
    techo5-churro-rootfs-<version>.tar.gz  its root filesystem (build-dot-rootfs.py --board churro, from
                                      the aarch64 inputs fetch-churro-inputs.py fetches)
    boot-churro-techo5.fit            the Echo Pop's Linux 6.18 kernel and init-churro ramdisk for boot_b,
                                      built from tools/linux/mt8519/kernel in TECHO5 (GPL-2.0)
    boot-churro-flash.fit             its read-only verification kernel, which install-churro.py boots
                                      from RAM before it writes anything (GPL-2.0)
    linux-6.18.56-techo5-mt8519-source.tar.xz  the complete source of both kernels
    echod-arm64-lidar                 the Echo Plus 2nd gen's daemon (-tags dot,lidar, arm64)
    techo5-lidar-rootfs-<version>.tar.gz  its update: Linux 7.3, device tree and root filesystem in one slot
    techo5-lidar-system-<version>.ext4.gz  its whole system partition, for a first install
    techo5-lidar-uboot-<version>.img  its U-Boot, for a first install (GPL-2.0)
    techo5-lidar-source.tar.xz        the complete source of its U-Boot, kernel and modules (GPL-2.0)
    techo5-lidar-inputs-<version>.tar  the Alpine packages and models it was built from
                                      all of the Echo Plus's come from tools/linux/build-lidar.sh
    techo5-dot-rescue-apks.tar        the packages the rescue initramfs is built from
    manifest.json                     versions, URLs, sizes and sha256 of all of those (cmd/mkmanifest)
    manifest.json.sig                 the release key's ed25519 signature over manifest.json

  The release is tagged dot-vX.Y.Z; the version inside it is vX.Y.Z. Those are different strings and
  the script keeps them apart, because a manifest carrying the tag is an update card nobody can clear.

  Nothing unit-specific is in any of them: no firmware, keys, Wi-Fi or Home Assistant identity, and no
  boot image (those are built per unit by the installer from the unit's own backup).

.EXAMPLE
  ./tools/release-dot.ps1 -Version v0.2.0 -Notes "First release." -DryRun
  ./tools/release-dot.ps1 -Version v0.2.0 -Notes "First release."
#>
param(
    [Parameter(Mandatory)][ValidatePattern('^v\d+\.\d+\.\d+(-[0-9A-Za-z.]+)?$')][string]$Version,
    [Parameter(Mandatory)][string]$Notes,
    # A TECHO5 checkout on main (or dot/mic-average): $env:TECHO5, else ../techo5 beside this repository.
    [string]$Techo5 = $(if ($env:TECHO5) { $env:TECHO5 } else { Join-Path (Join-Path (Join-Path $PSScriptRoot '..') '..') 'techo5' }),
    # The release signing key (ed25519 seed, base64); only the maintainer has it: $env:TECHO5_SIGN_KEY.
    [string]$SignKey = $env:TECHO5_SIGN_KEY,
    # How long units believe the signed manifest (mkmanifest -expires; a Go duration). A Dot release
    # older than this stops being offered until it is signed again, so an old manifest served again
    # cannot offer a release since replaced.
    [string]$ManifestExpires = '4320h',
    # The Dot's Bluetooth kernel (tools/linux/build-kernel.sh -o build/kernel), published with the release.
    [string]$Kernel = $(if ($env:TECHO5_DOT_KERNEL) { $env:TECHO5_DOT_KERNEL } else { Join-Path (Join-Path (Join-Path (Join-Path $PSScriptRoot '..') 'build') 'kernel') 'zImage-dtb' }),
    # The Echo 2nd gen's (radar) Bluetooth kernel (tools/linux/build-kernel.sh --board radar).
    [string]$KernelRadar = $(if ($env:TECHO5_DOT_KERNEL_RADAR) { $env:TECHO5_DOT_KERNEL_RADAR } else { Join-Path (Join-Path (Join-Path (Join-Path $PSScriptRoot '..') 'build') 'kernel-radar') 'zImage-dtb' }),
    # The Echo 2nd gen's Linux 6.1 kernel (tools/linux/build-kernel-61.sh).
    [string]$KernelRadar61 = $(if ($env:TECHO5_DOT_KERNEL_RADAR_61) { $env:TECHO5_DOT_KERNEL_RADAR_61 } else { Join-Path (Join-Path (Join-Path (Join-Path $PSScriptRoot '..') 'build') 'kernel-61') 'techo5-dot-kernel-61-radar.zImage-dtb' }),
    # Optional: the sha256 each kernel must have (from its build log), so a stale or swapped file is caught.
    [string]$KernelSha256 = '',
    [string]$KernelRadarSha256 = '',
    # Required: an old 6.1 kernel passes every other check, and leaves Bluetooth off (#211).
    [string]$KernelRadar61Sha256 = '',
    # Its complete source (tools/linux/build-kernel-61.sh --source-tarball), shipped beside it (GPL-2.0).
    [string]$KernelRadar61Source = (Join-Path (Join-Path (Join-Path (Join-Path $PSScriptRoot '..') 'build') 'kernel-61') 'techo5-dot-kernel-61-radar-source.tar.xz'),
    # bluez-alsa with its crash fix (tools/linux/build-bluealsa.sh -o build/bluealsa).
    [string]$Bluealsa = $(if ($env:TECHO5_BLUEALSA) { $env:TECHO5_BLUEALSA } else { Join-Path (Join-Path (Join-Path (Join-Path $PSScriptRoot '..') 'build') 'bluealsa') 'bluealsa' }),
    # The Echo Dot 3's wpa_supplicant (tools/linux/build-wpa-supplicant.sh -> build/wpa_supplicant).
    [string]$WpaSupplicant = (Join-Path (Join-Path (Join-Path (Join-Path $PSScriptRoot '..') 'build') 'wpa_supplicant') 'wpa_supplicant'),
    # The Echo Dot 3's Bluetooth modules and their source (tools/linux/build-bt-modules.sh --source-tarball,
    # copied to build/bt-modules and build/techo5-donut-bt-modules-source.tar.xz).
    [string]$BtModules = (Join-Path (Join-Path (Join-Path $PSScriptRoot '..') 'build') 'bt-modules'),
    [string]$BtModulesSource = (Join-Path (Join-Path (Join-Path $PSScriptRoot '..') 'build') 'techo5-donut-bt-modules-source.tar.xz'),
    # The same four for the 2019 Echo Dot 3's 32-bit kernel and their source (tools/linux/build-crumpet-bt-modules.sh
    # --source-tarball, copied to build/crumpet-bt-modules and build/techo5-crumpet-bt-modules-source.tar.xz).
    [string]$CrumpetBtModules = (Join-Path (Join-Path (Join-Path $PSScriptRoot '..') 'build') 'crumpet-bt-modules'),
    [string]$CrumpetBtModulesSource = (Join-Path (Join-Path (Join-Path $PSScriptRoot '..') 'build') 'techo5-crumpet-bt-modules-source.tar.xz'),
    # The Echo Dot 5's Bluetooth modules and their source (tools/linux/build-cannoli-bt-modules.sh --source-tarball,
    # copied to build/cannoli-bt-modules and build/techo5-cannoli-bt-modules-source.tar.xz).
    [string]$CannoliBtModules = (Join-Path (Join-Path (Join-Path $PSScriptRoot '..') 'build') 'cannoli-bt-modules'),
    # The Echo Dot 5's cannoli_hwfixup.ko (tools/linux/build-cannoli-hwfixup.sh), the one file whose sha256
    # tools/linux/cannoli-hwfixup/SHA256SUMS names. Its source is in the archive below.
    [string]$CannoliHwfixup = (Join-Path (Join-Path (Join-Path (Join-Path $PSScriptRoot '..') 'build') 'cannoli-hwfixup') 'cannoli_hwfixup.ko'),
    [string]$CannoliBtModulesSource = (Join-Path (Join-Path (Join-Path $PSScriptRoot '..') 'build') 'techo5-cannoli-bt-modules-source.tar.xz'),
    # The Echo Dot 4's modules for its 4.9 kernel, Bluetooth and t5_dsphold, and their source (tools/linux/build-brownie-bt-modules.sh
    # --source-tarball, copied to build/brownie-bt-modules and build/techo5-brownie-bt-modules-source.tar.xz).
    [string]$BrownieBtModules = (Join-Path (Join-Path (Join-Path $PSScriptRoot '..') 'build') 'brownie-bt-modules'),
    [string]$BrownieBtModulesSource = (Join-Path (Join-Path (Join-Path $PSScriptRoot '..') 'build') 'techo5-brownie-bt-modules-source.tar.xz'),
    # Spotify Connect's receiver for the Echo Dot 4 and 5: TECHO5's tools/linux/build-librespot.sh as it is now, built for
    # size (about 5 MB), because beside Fire OS their images only just fit. The other devices keep bin/techo5-librespot,
    # until somebody has played music with this one.
    [string]$LibrespotSmall = (Join-Path (Join-Path (Join-Path $PSScriptRoot '..') 'bin') 'techo5-librespot-small'),
    # The build inputs (docs/building.md): $env:TECHO5_INPUTS, else inputs/ in this repository.
    [string]$Inputs = $(if ($env:TECHO5_INPUTS) { $env:TECHO5_INPUTS } else { Join-Path (Join-Path $PSScriptRoot '..') 'inputs' }),
    # Android NDK for building pryon_stream (TECHO5 tools/vendorwake/build.sh): $env:NDK, $env:ANDROID_NDK_HOME, or ~/Android/Sdk/ndk/28.2.13676358.
    [string]$Ndk = $(if ($env:NDK) { $env:NDK } elseif ($env:ANDROID_NDK_HOME) { $env:ANDROID_NDK_HOME } else { Join-Path (Join-Path (Join-Path (Join-Path $HOME 'Android') 'Sdk') 'ndk') '28.2.13676358' }),
    [string]$Go = 'go',
    [switch]$Prerelease,
    # The echod-arm-dot TECHO5's "Build release binaries" GitHub Actions workflow built for this release
    # (in the TECHO5 checkout: git tag dot-$Version; git push origin dot-$Version). When given, skips
    # building the daemon here, so the release ships exactly what CI attested — but only once
    # `gh attestation verify` confirms CI built it from refs/tags/dot-$Version: a binary built from a
    # branch or by hand is stamped with another version, and Home Assistant would then offer the
    # update forever after it was installed.
    [string]$PrebuiltArmDot = '',
    # The same for the Echo Dot 3's echod-arm-donut, Echo Dot 5's echod-arm-cannoli, Echo Dot 4's
    # echod-arm-brownie and Echo 4th gen's echod-arm-laser, from the same CI run.
    [string]$PrebuiltArmDonut = '',
    # The Echo 3rd gen's echod-arm-pascal, from the same CI run.
    [string]$PrebuiltArmPascal = '',
    # A release without the Echo 3rd gen's files. Its units then stay on the version they run.
    [switch]$NoPascal,
    [string]$PrebuiltArmCannoli = '',
    [string]$PrebuiltArmBrownie = '',
    [string]$PrebuiltArmLaser = '',
    # The Echo Pop 1st gen's echod-arm64-churro (arm64), from the same CI run.
    [string]$PrebuiltArm64Churro = '',
    # The Echo Pop's aarch64 inputs (tools/linux/fetch-churro-inputs.py): Alpine, packages, MT7663 firmware,
    # wake word models. Never the armv7 Dots' -Inputs.
    [string]$InputsChurro = (Join-Path (Join-Path $PSScriptRoot '..') 'inputs-churro'),
    # The Echo Pop's two kernels and their complete source, built by TECHO5's tools/linux/mt8519/kernel
    # (build.sh, BOARD=churro), and the sha256 each must have (from that build's SHA256SUMS): a stale or
    # swapped kernel is refused rather than shipped.
    [string]$ChurroBootFit = (Join-Path (Join-Path (Join-Path (Join-Path $PSScriptRoot '..') 'build') 'kernel-churro') 'boot-churro-techo5.fit'),
    [string]$ChurroFlashFit = (Join-Path (Join-Path (Join-Path (Join-Path $PSScriptRoot '..') 'build') 'kernel-churro') 'boot-churro-flash.fit'),
    [string]$ChurroKernelSource = (Join-Path (Join-Path (Join-Path (Join-Path $PSScriptRoot '..') 'build') 'kernel-churro') 'linux-6.18.56-techo5-mt8519-source.tar.xz'),
    [string]$ChurroBootFitSha256 = '',
    [string]$ChurroFlashFitSha256 = '',
    # The Echo Dot 4th gen on Linux 6.18: CI's echod-arm64-brownie, and the kernel and its complete source, built
    # by TECHO5's tools/linux/mt8512/kernel (build.sh with TECHO5=1, GO= and T5_RETURN_FLOOR=, its boot-brownie-techo5.fit),
    # with the sha256 from that build's SHA256SUMS. The image takes the Echo Pop's -InputsChurro.
    [string]$PrebuiltArm64Brownie = '',
    [string]$Brownie618BootFit = (Join-Path (Join-Path (Join-Path (Join-Path $PSScriptRoot '..') 'build') 'kernel-brownie618') 'boot-brownie-techo5.fit'),
    [string]$Brownie618KernelSource = (Join-Path (Join-Path (Join-Path (Join-Path $PSScriptRoot '..') 'build') 'kernel-brownie618') 'linux-6.18.56-techo5-mt8512-source.tar.xz'),
    [string]$Brownie618BootFitSha256 = '',
    # Leave the Echo Dot 4th gen's 6.18 files out. Said out loud, because a Dot 4 already on 6.18 is offered
    # nothing by a release without them.
    [switch]$NoBrownie618,
    # The Echo Plus 2nd gen: CI's echod-arm64-lidar, and the release folder tools/linux/build-lidar.sh made with that
    # same file (`build-lidar.sh boot`, then `system --daemon echod-arm64-lidar --release <version>`; Linux, with Docker
    # or Podman), copied to build/lidar-release.
    [string]$PrebuiltArm64Lidar = '',
    [string]$LidarRelease = (Join-Path (Join-Path (Join-Path $PSScriptRoot '..') 'build') 'lidar-release'),
    # A release without the Echo Plus 2nd gen's files. Its units then stay on the version they run.
    [switch]$NoLidar,
    # The sources of the programs the root filesystems carry built from others' sources (Shairport Sync,
    # nqptp, librespot; NOTICE), from TECHO5's tools/linux/third-party-sources.sh: their licenses want the
    # source beside the binaries. Published as techo5-third-party-sources.tar.gz.
    [string]$ThirdPartySources = '',
    # Build and sign everything into bin\release\<version>, publish nothing.
    [switch]$DryRun
)
$ErrorActionPreference = 'Stop'
if (-not $DryRun -and (-not $ThirdPartySources -or -not (Test-Path $ThirdPartySources))) {
    throw "no -ThirdPartySources archive: build it with TECHO5's tools/linux/third-party-sources.sh"
}
$repo = 'HuskerMinion/techo5-dot'
# The tag says which device a release is for; the version says which build it is. They are not the same
# string and must not be swapped: the tag names the release (and the CI tag the binary was attested
# from), while $Version is what the daemon is stamped with and the only thing that belongs in the
# manifest. A manifest naming the tag differs forever from what a Dot reports as running, and Home
# Assistant offers an update whenever the two differ - which is how v0.5.9 and v0.5.10 shipped with an
# update card nobody could clear. mkmanifest refuses a tag now; this script keeps them apart.
$tag = "dot-$Version"
$root = Resolve-Path (Join-Path $PSScriptRoot '..')
$out = Join-Path (Join-Path (Join-Path $root 'bin') 'release') $Version
New-Item -ItemType Directory -Force $out | Out-Null
if (-not $SignKey -or -not (Test-Path $SignKey)) { throw "no release signing key: set TECHO5_SIGN_KEY or pass -SignKey" }
if (-not (Test-Path $Kernel)) { throw "no Bluetooth kernel at ${Kernel}: build it (tools/linux/build-kernel.sh -o build/kernel) or pass -Kernel" }
if (-not (Test-Path $KernelRadar)) { throw "no radar Bluetooth kernel at ${KernelRadar}: build it (tools/linux/build-kernel.sh --board radar) or pass -KernelRadar" }
if (-not (Test-Path $KernelRadar61)) { throw "no radar Linux 6.1 kernel at ${KernelRadar61}: build it (tools/linux/build-kernel-61.sh) or pass -KernelRadar61" }
# The 6.1 kernel is GPL-2.0 (LibreEcho-Linux): it ships only with its complete source beside it.
if (-not (Test-Path $KernelRadar61Source)) { throw "no radar Linux 6.1 kernel source at ${KernelRadar61Source}: build-kernel-61.sh --source-tarball writes it, or pass -KernelRadar61Source" }
if (-not $KernelRadar61Sha256) { throw "pass -KernelRadar61Sha256, the sha256 build-kernel-61.sh printed: a 6.1 kernel without this checkout's patches leaves Bluetooth off on the Echo 2nd gen" }
# And with the source it was built from: what this checkout adds to LibreEcho's tree, file by file.
$radar61Src = Join-Path ([IO.Path]::GetTempPath()) "techo5-radar61-$([guid]::NewGuid().ToString('N'))"
New-Item -ItemType Directory -Force $radar61Src | Out-Null
try {
    & tar -xf $KernelRadar61Source -C $radar61Src 'techo5-dot-kernel-61-radar-source/techo5'
    if ($LASTEXITCODE -ne 0) { throw "$KernelRadar61Source does not have this checkout's part of the 6.1 kernel's source: write it again (build-kernel-61.sh --source-tarball)" }
    $radar61Has = Join-Path (Join-Path $radar61Src 'techo5-dot-kernel-61-radar-source') 'techo5'
    $radar61Here = Join-Path (Join-Path $root 'tools') 'linux'
    $radar61Files = @('build-kernel-61.sh', 'kernel-61-radar.fragment')
    foreach ($d in $radar61Has, $radar61Here) { $radar61Files += @(Get-ChildItem (Join-Path $d 'kernel-61-patches') -File | ForEach-Object { Join-Path 'kernel-61-patches' $_.Name }) }
    foreach ($f in ($radar61Files | Select-Object -Unique)) {
        $shipped = Join-Path $radar61Has $f
        $here = Join-Path $radar61Here $f
        # Line by line: a Windows checkout may have other line endings.
        $same = (Test-Path $shipped -PathType Leaf) -and (Test-Path $here -PathType Leaf) -and
            ((@(Get-Content $shipped) -join "`n") -ceq (@(Get-Content $here) -join "`n"))
        if (-not $same) { throw "$KernelRadar61Source and this checkout differ in ${f}: write it again (build-kernel-61.sh --source-tarball)" }
    }
} finally {
    Remove-Item -Recurse -Force $radar61Src -ErrorAction SilentlyContinue
}
# The Echo Pop's kernels: each a FIT (a flattened device tree, magic d00dfeed), the two different, each the
# sha256 its build logged (required: the boot one is what every Pop runs), and GPL-2.0, so only with their
# complete source beside them.
$fits = @(
        @{ Name = '-ChurroBootFit'; Path = $ChurroBootFit; Want = $ChurroBootFitSha256; What = 'Echo Pop'; Soc = 'mt8519' },
        @{ Name = '-ChurroFlashFit'; Path = $ChurroFlashFit; Want = $ChurroFlashFitSha256; What = 'Echo Pop'; Soc = 'mt8519' })
if (-not $NoBrownie618) {
    $fits += @{ Name = '-Brownie618BootFit'; Path = $Brownie618BootFit; Want = $Brownie618BootFitSha256; What = 'Echo Dot 4 6.18'; Soc = 'mt8512' }
}
foreach ($k in $fits) {
    if (-not (Test-Path -LiteralPath $k.Path -PathType Leaf)) { throw "no $($k.What) kernel at $($k.Path): build it (TECHO5 tools/linux/$($k.Soc)/kernel/build.sh) or pass $($k.Name)" }
    if (-not $k.Want) { throw "$($k.Name)Sha256 is required: the sha256 from the kernel build's SHA256SUMS" }
    $fs = [IO.File]::OpenRead($k.Path)
    try { $magic = New-Object byte[] 4; [void]$fs.Read($magic, 0, 4) } finally { $fs.Dispose() }
    if (($magic | ForEach-Object { $_.ToString('x2') }) -join '' -ne 'd00dfeed') { throw "$($k.Name) $($k.Path) is not a FIT image" }
    $h = (Get-FileHash -Algorithm SHA256 -LiteralPath $k.Path).Hash.ToLower()
    if ($h -ne $k.Want.ToLower()) { throw "$($k.Name) $($k.Path) has sha256 $h, not $($k.Want)" }
}
if ($ChurroBootFitSha256.ToLower() -eq $ChurroFlashFitSha256.ToLower()) { throw "-ChurroBootFit and -ChurroFlashFit are the same file: each is its own kernel" }
if (-not (Test-Path -LiteralPath $ChurroKernelSource -PathType Leaf)) { throw "no Echo Pop kernel source at ${ChurroKernelSource}: the kernel build writes it beside the FITs, or pass -ChurroKernelSource" }
if (-not $NoBrownie618) {
    if ($Brownie618BootFitSha256.ToLower() -in $ChurroBootFitSha256.ToLower(), $ChurroFlashFitSha256.ToLower()) { throw "-Brownie618BootFit is one of the Echo Pop's kernels: each board has its own" }
    if (-not (Test-Path -LiteralPath $Brownie618KernelSource -PathType Leaf)) { throw "no Echo Dot 4 6.18 kernel source at ${Brownie618KernelSource}: the kernel build writes it beside the FIT, or pass -Brownie618KernelSource" }
}
if (-not (Test-Path (Join-Path $InputsChurro 'busybox.static'))) { throw "no Echo Pop inputs at ${InputsChurro}: fetch them (tools/linux/fetch-churro-inputs.py) or pass -InputsChurro" }
if (-not $NoLidar) {
    if (-not $PrebuiltArm64Lidar) { throw "-PrebuiltArm64Lidar is required: the Echo Plus 2nd gen's files are built around CI's daemon (or pass -NoLidar)" }
    if (-not (Test-Path -LiteralPath $LidarRelease -PathType Container)) { throw "no Echo Plus 2nd gen files at ${LidarRelease}: build them (tools/linux/build-lidar.sh), or pass -LidarRelease or -NoLidar" }
}
# A kernel on the wrong board comes up on the other board's device trees, if at all, and leaves no rescue
# to reach, so each kernel is proved to be its board's before anything is built: the two must differ,
# and each must carry its own board's config (CONFIG_ARCH_MTK_PROJECT, read by tools/dotimage.py).
$py = if ($IsLinux -or $IsMacOS) { 'python3' } else { 'python' }
# Two of the Echo Dot 4th gen's tools need Linux programs (sqfstar from squashfs-tools 4.6 or later, liblzo2).
# On Windows they run in WSL, asked for here so that a PC without them stops before anything is built.
function ConvertTo-LinuxPath([string]$Path) {
    if ($IsLinux) { return $Path }
    $p = (& wsl.exe -e wslpath -a -u ($Path -replace '\\', '/')) -join ''
    if ($LASTEXITCODE -ne 0 -or -not $p) { throw "WSL has no path for $Path" }
    return $p.Trim()
}
function Invoke-LinuxPython([string[]]$Arguments) {
    if ($IsLinux) { & python3 @Arguments } else { & wsl.exe -e python3 @Arguments }
}
Invoke-LinuxPython @((ConvertTo-LinuxPath (Join-Path (Join-Path (Join-Path $root 'tools') 'linux') 'brownie-tree-flash-bytes.py')), '--check')
if ($LASTEXITCODE -ne 0) { throw "the Echo Dot 4th gen's size tool needs liblzo2 (on Windows, in WSL): apt install liblzo2-2" }
if (-not $NoBrownie618) {
    if ($IsLinux) { & sqfstar -version | Out-Null } else { & wsl.exe -e sqfstar -version | Out-Null }
    if ($LASTEXITCODE -ne 0) { throw "the Echo Dot 4th gen's 6.18 image needs sqfstar (on Windows, in WSL): apt install squashfs-tools" }
}
# What a root filesystem tarball takes on the Echo Dot 4th gen's flash, for the manifest.
function Get-TreeFlashBytes([string]$Tarball) {
    $n = (Invoke-LinuxPython @((ConvertTo-LinuxPath (Join-Path (Join-Path (Join-Path $root 'tools') 'linux') 'brownie-tree-flash-bytes.py')), (ConvertTo-LinuxPath $Tarball))) -join ''
    if ($LASTEXITCODE -ne 0 -or $n.Trim() -notmatch '^[1-9]\d{6,9}$') { throw "could not work out what $Tarball takes on flash (got '$n')" }
    return $n.Trim()
}
$kernelHash = (Get-FileHash -Algorithm SHA256 $Kernel).Hash.ToLower()
$kernelRadarHash = (Get-FileHash -Algorithm SHA256 $KernelRadar).Hash.ToLower()
$kernelRadar61Hash = (Get-FileHash -Algorithm SHA256 $KernelRadar61).Hash.ToLower()
if ($kernelHash -eq $kernelRadarHash) { throw "-Kernel and -KernelRadar are the same kernel ($kernelHash): each board needs its own" }
# dotimage.py prints "radar 6.1" for the 6.1 kernel, so each of the three is only ever taken for its own.
foreach ($k in @(
        @{ Name = '-Kernel'; Path = $Kernel; Board = 'biscuit'; Hash = $kernelHash; Want = $KernelSha256 },
        @{ Name = '-KernelRadar'; Path = $KernelRadar; Board = 'radar'; Hash = $kernelRadarHash; Want = $KernelRadarSha256 },
        @{ Name = '-KernelRadar61'; Path = $KernelRadar61; Board = 'radar 6.1'; Hash = $kernelRadar61Hash; Want = $KernelRadar61Sha256 })) {
    if ($k.Want -and $k.Hash -ne $k.Want.ToLower()) { throw "$($k.Name) $($k.Path) has sha256 $($k.Hash), not $($k.Want)" }
    $board = (& $py (Join-Path (Join-Path $root 'tools') 'dotimage.py') board $k.Path) -join ''
    if ($LASTEXITCODE -ne 0) { throw "could not read the board of $($k.Name) $($k.Path)" }
    if (-not $board) { throw "$($k.Name) $($k.Path) carries no kernel config (CONFIG_IKCONFIG) to tell its board by" }
    if ($board -ne $k.Board) { throw "$($k.Name) $($k.Path) was built for $board, not $($k.Board)" }
}
# Amazon's wake engine runs in a seccomp sandbox (vendorwake-exec), and fails closed without it (#866): a
# 6.1 kernel left over from before kernel-61-radar.fragment turned it on would ship with no error.
foreach ($opt in 'CONFIG_SECCOMP', 'CONFIG_SECCOMP_FILTER') {
    $v = (& $py (Join-Path (Join-Path $root 'tools') 'dotimage.py') config $KernelRadar61 $opt) -join ''
    if ($LASTEXITCODE -ne 0 -or $v -ne 'y') { throw "-KernelRadar61 $KernelRadar61 has no $opt=y: rebuild it with tools/linux/build-kernel-61.sh" }
}
if (-not (Test-Path (Join-Path $Techo5 'echod'))) { throw "no TECHO5 checkout at ${Techo5}: set TECHO5 or pass -Techo5" }
if (-not (Test-Path $LibrespotSmall -PathType Leaf)) { throw "no techo5-librespot built for size at ${LibrespotSmall}: build it (TECHO5's tools/linux/build-librespot.sh -o bin/techo5-librespot-small) or pass -LibrespotSmall" }
$librespotBytes = (Get-Item $LibrespotSmall).Length
if ($librespotBytes -gt 6000000) { throw "$LibrespotSmall is $librespotBytes bytes, so it is not the one built for size (about 5.3 MB): the Echo Dot 5's update would not fit beside Fire OS" }
if (-not (Test-Path $WpaSupplicant)) { throw "no Echo Dot 3 wpa_supplicant at ${WpaSupplicant}: build it (tools/linux/build-wpa-supplicant.sh) or pass -WpaSupplicant" }
foreach ($m in 'cmac', 'bluetooth', 'hci_vhci', 'rfcomm') {
    if (-not (Test-Path (Join-Path $BtModules "$m.ko"))) { throw "no $m.ko in ${BtModules}: build them (tools/linux/build-bt-modules.sh) or pass -BtModules" }
    if (-not (Test-Path (Join-Path $CrumpetBtModules "$m.ko"))) { throw "no $m.ko in ${CrumpetBtModules}: build them (tools/linux/build-crumpet-bt-modules.sh) or pass -CrumpetBtModules" }
}
# The modules are GPL-2.0: they ship only with their complete source beside them.
if (-not (Test-Path $BtModulesSource)) { throw "no module source at ${BtModulesSource}: build-bt-modules.sh --source-tarball writes it" }
if (-not (Test-Path $CrumpetBtModulesSource)) { throw "no 2019 Echo Dot 3 module source at ${CrumpetBtModulesSource}: build-crumpet-bt-modules.sh --source-tarball writes it" }
$cannoliOrder = Join-Path $CannoliBtModules 'load-order'
if (-not (Test-Path $cannoliOrder)) { throw "no load-order in ${CannoliBtModules}: build them (tools/linux/build-cannoli-bt-modules.sh) or pass -CannoliBtModules" }
foreach ($m in (Get-Content $cannoliOrder | Where-Object { $_.Trim() })) {
    if (-not (Test-Path (Join-Path $CannoliBtModules "$($m.Trim()).ko"))) { throw "no $($m.Trim()).ko in ${CannoliBtModules}: build them (tools/linux/build-cannoli-bt-modules.sh) or pass -CannoliBtModules" }
}
if (-not (Test-Path $CannoliBtModulesSource)) { throw "no Echo Dot 5 module source at ${CannoliBtModulesSource}: build-cannoli-bt-modules.sh --source-tarball writes it" }
# cannoli_hwfixup.ko: the one file checked against every stock kernel (tools/cannoli_module.py), by its sha256.
# A rebuild need not give the same bytes, so another file is checked and pinned first (docs/building.md).
if (-not (Test-Path $CannoliHwfixup -PathType Leaf)) { throw "no Echo Dot 5 cannoli_hwfixup.ko at ${CannoliHwfixup}: put the checked one there or pass -CannoliHwfixup" }
$hwfixupDir = Join-Path (Join-Path (Join-Path $root 'tools') 'linux') 'cannoli-hwfixup'
$hwfixupPin = @(Get-Content (Join-Path $hwfixupDir 'SHA256SUMS') | Where-Object { $_ -match '^[0-9a-f]{64}  cannoli_hwfixup\.ko$' })
if ($hwfixupPin.Count -ne 1) { throw "$hwfixupDir/SHA256SUMS does not name one cannoli_hwfixup.ko" }
$hwfixupWant = $hwfixupPin[0].Substring(0, 64)
$hwfixupGot = (Get-FileHash -Algorithm SHA256 -LiteralPath $CannoliHwfixup).Hash.ToLowerInvariant()
if ($hwfixupGot -ne $hwfixupWant) { throw "$CannoliHwfixup has sha256 $hwfixupGot, not the checked module's $hwfixupWant" }
# GPL-2.0: it ships only with its source, which must be this checkout's.
$hwfixupSrc = Join-Path ([IO.Path]::GetTempPath()) "techo5-hwfixup-$([guid]::NewGuid().ToString('N'))"
New-Item -ItemType Directory -Force $hwfixupSrc | Out-Null
try {
    $hwfixupFiles = 'cannoli_hwfixup.c', 'ring_id.h', 'Kbuild'
    & tar -xf $CannoliBtModulesSource -C $hwfixupSrc @($hwfixupFiles | ForEach-Object { "5.4/techo5-cannoli-hwfixup/$_" })
    if ($LASTEXITCODE -ne 0) { throw "$CannoliBtModulesSource does not have cannoli_hwfixup.ko's source: write it again (tools/linux/build-cannoli-bt-modules.sh --source-tarball)" }
    foreach ($f in $hwfixupFiles) {
        $shipped = @(Get-Content (Join-Path (Join-Path (Join-Path $hwfixupSrc '5.4') 'techo5-cannoli-hwfixup') $f)) -join "`n"
        $here = @(Get-Content (Join-Path $hwfixupDir $f)) -join "`n"
        if ($shipped -cne $here) { throw "$CannoliBtModulesSource does not have this checkout's $f for cannoli_hwfixup.ko: write it again (tools/linux/build-cannoli-bt-modules.sh --source-tarball)" }
    }
} finally {
    Remove-Item -Recurse -Force $hwfixupSrc
}
$brownieOrder = Join-Path $BrownieBtModules 'load-order'
if (-not (Test-Path $brownieOrder)) { throw "no load-order in ${BrownieBtModules}: build them (tools/linux/build-brownie-bt-modules.sh) or pass -BrownieBtModules" }
$brownieBt = @(Get-Content $brownieOrder | Where-Object { $_.Trim() } | ForEach-Object { $_.Trim() })
if (-not $brownieBt.Count) { throw "the load-order in $BrownieBtModules names no module" }
foreach ($m in $brownieBt) {
    if (-not (Test-Path (Join-Path $BrownieBtModules "$m.ko"))) { throw "no $m.ko in ${BrownieBtModules}: build them (tools/linux/build-brownie-bt-modules.sh) or pass -BrownieBtModules" }
}
if (-not (Test-Path (Join-Path $BrownieBtModules 't5_dsphold.ko'))) { throw "no t5_dsphold.ko in ${BrownieBtModules}: build it (tools/linux/build-brownie-bt-modules.sh) or pass -BrownieBtModules" }
if (-not (Test-Path $BrownieBtModulesSource)) { throw "no Echo Dot 4 module source at ${BrownieBtModulesSource}: build-brownie-bt-modules.sh --source-tarball writes it" }
# A source tarball from before t5_dsphold, or with another version of it, is not the shipped module's source.
$dspholdShipped = (& tar -xOf $BrownieBtModulesSource src/techo5-dsphold/t5_dsphold.c) -join "`n"
$dspholdHere = @(Get-Content (Join-Path (Join-Path (Join-Path (Join-Path $root 'tools') 'linux') 'dsphold') 't5_dsphold.c')) -join "`n"
if ($dspholdShipped -cne $dspholdHere) { throw "$BrownieBtModulesSource does not have this checkout's t5_dsphold.c: build the modules and their source again (tools/linux/build-brownie-bt-modules.sh --source-tarball)" }

$branch = "$(git -C $Techo5 branch --show-current)".Trim()  # empty, not null, when detached
# A detached checkout is fine only at this release's tag (rebuilding a release that main has moved past).
$atTag = (-not $branch) -and ((git -C $Techo5 rev-list -n 1 "refs/tags/$tag" 2>$null) -eq (git -C $Techo5 rev-parse HEAD))
if (-not $atTag -and $branch -notin 'main', 'dot/mic-average') { throw "$Techo5 is on '$branch', not main, dot/mic-average or tag $tag" }
if (git -C $Techo5 status --porcelain -- echod cmd tools/vendorwake) { throw "$Techo5 has uncommitted daemon or vendor-wake helper changes; commit them first" }
if (git -C $root status --porcelain -- tools) { throw "this repository has uncommitted tool changes; commit them first" }
$commit = (git -C $Techo5 rev-parse --short HEAD).Trim()
# The vendor-wake launcher and helper are built from this checkout, so with CI's daemons they must be
# the tag's commit: the two share the helper protocol and the sandbox config.
# Which board a prebuilt daemon is for: `gh attestation verify` only proves the file is one of the files CI
# attested for the tag, and every board's daemon is, so a Dot 5 daemon passed as the Dot 4's would pass it.
# CI's SHA256SUMS (downloaded beside the daemons from the same run) names each one: the file must be the
# one under its own name.
function Assert-PrebuiltIs([string]$Path, [string]$Name) {
    $sums = Join-Path (Split-Path -Parent $Path) 'SHA256SUMS'
    if (-not (Test-Path -LiteralPath $sums -PathType Leaf)) { throw "no SHA256SUMS beside ${Path}: download it from the same CI run" }
    $line = Get-Content -LiteralPath $sums | Where-Object { $_ -match "^([0-9a-f]{64}) [ *]$([regex]::Escape($Name))$" } | Select-Object -First 1
    if (-not $line) { throw "$sums has no line for $Name" }
    $want = ($line -split '\s+')[0]
    $got = (Get-FileHash -Algorithm SHA256 -LiteralPath $Path).Hash.ToLowerInvariant()
    if ($got -ne $want) { throw "$Path is not CI's $Name (sha256 $got, SHA256SUMS says $want)" }
}
# With CI's daemons for the others, one built here would be the only one nobody attested.
if (-not $NoPascal -and $PrebuiltArmDonut -and -not $PrebuiltArmPascal) { throw "-PrebuiltArmPascal is required with CI's other daemons (or pass -NoPascal)" }
if ($PrebuiltArmDot -or $PrebuiltArmDonut -or $PrebuiltArmPascal -or $PrebuiltArmCannoli -or $PrebuiltArmBrownie -or $PrebuiltArmLaser -or $PrebuiltArm64Churro -or $PrebuiltArm64Brownie -or $PrebuiltArm64Lidar) {
    $tagCommit = (git -C $Techo5 rev-list -n 1 "refs/tags/$tag" 2>$null)
    if (-not $tagCommit -or $tagCommit.Trim() -ne (git -C $Techo5 rev-parse HEAD).Trim()) { throw "$Techo5 HEAD is not tag ${tag}: check out the tag so the vendor-wake helpers match CI's daemons" }
}
$date = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
$pkg = 'github.com/HuskerMinion/techo5/echod/internal/layout'
$ldflags = "-s -w -X '$pkg.Version=$Version' -X '$pkg.GitCommit=$commit' -X '$pkg.BuildDate=$date'"

if ($PrebuiltArmDot) {
    Write-Host "== using prebuilt echod-arm-dot (CI, tag $tag)"
    if (-not (Test-Path -LiteralPath $PrebuiltArmDot -PathType Leaf)) { throw "prebuilt binary not found: $PrebuiltArmDot" }
    & gh attestation verify $PrebuiltArmDot --repo HuskerMinion/techo5 --source-ref "refs/tags/$tag" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "$PrebuiltArmDot is not attested as built by CI from tag $tag" }
    Assert-PrebuiltIs $PrebuiltArmDot 'echod-arm-dot'
    Copy-Item $PrebuiltArmDot (Join-Path $out 'echod-arm-dot') -Force
} else {
    Write-Host "== building echod-arm-dot $Version (TECHO5 $commit)"
    $env:GOOS = 'linux'; $env:GOARCH = 'arm'; $env:GOARM = '7'; $env:CGO_ENABLED = '0'
    try {
        Push-Location (Join-Path $Techo5 'echod')
        & $Go build -tags dot -trimpath -ldflags $ldflags -o (Join-Path $out 'echod-arm-dot') ./cmd/echod
        if ($LASTEXITCODE -ne 0) { throw 'daemon build failed' }
        Pop-Location
    } finally {
        $env:GOOS = $null; $env:GOARCH = $null; $env:GOARM = $null; $env:CGO_ENABLED = $null
    }
}
if ($PrebuiltArmDonut) {
    Write-Host "== using prebuilt echod-arm-donut (CI, tag $tag)"
    if (-not (Test-Path -LiteralPath $PrebuiltArmDonut -PathType Leaf)) { throw "prebuilt binary not found: $PrebuiltArmDonut" }
    & gh attestation verify $PrebuiltArmDonut --repo HuskerMinion/techo5 --source-ref "refs/tags/$tag" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "$PrebuiltArmDonut is not attested as built by CI from tag $tag" }
    Assert-PrebuiltIs $PrebuiltArmDonut 'echod-arm-donut'
    Copy-Item $PrebuiltArmDonut (Join-Path $out 'echod-arm-donut') -Force
} else {
    Write-Host "== building echod-arm-donut $Version (TECHO5 $commit)"
    $env:GOOS = 'linux'; $env:GOARCH = 'arm'; $env:GOARM = '7'; $env:CGO_ENABLED = '0'
    try {
        Push-Location (Join-Path $Techo5 'echod')
        & $Go build -tags dot,donut -trimpath -ldflags $ldflags -o (Join-Path $out 'echod-arm-donut') ./cmd/echod
        if ($LASTEXITCODE -ne 0) { throw 'daemon build failed' }
        Pop-Location
    } finally {
        $env:GOOS = $null; $env:GOARCH = $null; $env:GOARM = $null; $env:CGO_ENABLED = $null
    }
}
if (-not $NoPascal) {
    if ($PrebuiltArmPascal) {
        Write-Host "== using prebuilt echod-arm-pascal (CI, tag $tag)"
        if (-not (Test-Path -LiteralPath $PrebuiltArmPascal -PathType Leaf)) { throw "prebuilt binary not found: $PrebuiltArmPascal" }
        & gh attestation verify $PrebuiltArmPascal --repo HuskerMinion/techo5 --source-ref "refs/tags/$tag" | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "$PrebuiltArmPascal is not attested as built by CI from tag $tag" }
        Assert-PrebuiltIs $PrebuiltArmPascal 'echod-arm-pascal'
        Copy-Item $PrebuiltArmPascal (Join-Path $out 'echod-arm-pascal') -Force
    } else {
        Write-Host "== building echod-arm-pascal $Version (TECHO5 $commit)"
        $env:GOOS = 'linux'; $env:GOARCH = 'arm'; $env:GOARM = '7'; $env:CGO_ENABLED = '0'
        try {
            Push-Location (Join-Path $Techo5 'echod')
            & $Go build -tags dot,donut,pascal -trimpath -ldflags $ldflags -o (Join-Path $out 'echod-arm-pascal') ./cmd/echod
            if ($LASTEXITCODE -ne 0) { throw 'daemon build failed' }
            Pop-Location
        } finally {
            $env:GOOS = $null; $env:GOARCH = $null; $env:GOARM = $null; $env:CGO_ENABLED = $null
        }
    }
}
if ($PrebuiltArmCannoli) {
    Write-Host "== using prebuilt echod-arm-cannoli (CI, tag $tag)"
    if (-not (Test-Path -LiteralPath $PrebuiltArmCannoli -PathType Leaf)) { throw "prebuilt binary not found: $PrebuiltArmCannoli" }
    & gh attestation verify $PrebuiltArmCannoli --repo HuskerMinion/techo5 --source-ref "refs/tags/$tag" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "$PrebuiltArmCannoli is not attested as built by CI from tag $tag" }
    Assert-PrebuiltIs $PrebuiltArmCannoli 'echod-arm-cannoli'
    Copy-Item $PrebuiltArmCannoli (Join-Path $out 'echod-arm-cannoli') -Force
} else {
    Write-Host "== building echod-arm-cannoli $Version (TECHO5 $commit)"
    $env:GOOS = 'linux'; $env:GOARCH = 'arm'; $env:GOARM = '7'; $env:CGO_ENABLED = '0'
    try {
        Push-Location (Join-Path $Techo5 'echod')
        & $Go build -tags dot,cannoli -trimpath -ldflags $ldflags -o (Join-Path $out 'echod-arm-cannoli') ./cmd/echod
        if ($LASTEXITCODE -ne 0) { throw 'daemon build failed' }
        Pop-Location
    } finally {
        $env:GOOS = $null; $env:GOARCH = $null; $env:GOARM = $null; $env:CGO_ENABLED = $null
    }
}
if ($PrebuiltArmBrownie) {
    Write-Host "== using prebuilt echod-arm-brownie (CI, tag $tag)"
    if (-not (Test-Path -LiteralPath $PrebuiltArmBrownie -PathType Leaf)) { throw "prebuilt binary not found: $PrebuiltArmBrownie" }
    & gh attestation verify $PrebuiltArmBrownie --repo HuskerMinion/techo5 --source-ref "refs/tags/$tag" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "$PrebuiltArmBrownie is not attested as built by CI from tag $tag" }
    Assert-PrebuiltIs $PrebuiltArmBrownie 'echod-arm-brownie'
    Copy-Item $PrebuiltArmBrownie (Join-Path $out 'echod-arm-brownie') -Force
} else {
    Write-Host "== building echod-arm-brownie $Version (TECHO5 $commit)"
    $env:GOOS = 'linux'; $env:GOARCH = 'arm'; $env:GOARM = '7'; $env:CGO_ENABLED = '0'
    try {
        Push-Location (Join-Path $Techo5 'echod')
        & $Go build -tags dot,cannoli,brownie -trimpath -ldflags $ldflags -o (Join-Path $out 'echod-arm-brownie') ./cmd/echod
        if ($LASTEXITCODE -ne 0) { throw 'daemon build failed' }
        Pop-Location
    } finally {
        $env:GOOS = $null; $env:GOARCH = $null; $env:GOARM = $null; $env:CGO_ENABLED = $null
    }
}
if ($PrebuiltArmLaser) {
    Write-Host "== using prebuilt echod-arm-laser (CI, tag $tag)"
    if (-not (Test-Path -LiteralPath $PrebuiltArmLaser -PathType Leaf)) { throw "prebuilt binary not found: $PrebuiltArmLaser" }
    & gh attestation verify $PrebuiltArmLaser --repo HuskerMinion/techo5 --source-ref "refs/tags/$tag" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "$PrebuiltArmLaser is not attested as built by CI from tag $tag" }
    Assert-PrebuiltIs $PrebuiltArmLaser 'echod-arm-laser'
    Copy-Item $PrebuiltArmLaser (Join-Path $out 'echod-arm-laser') -Force
} else {
    Write-Host "== building echod-arm-laser $Version (TECHO5 $commit)"
    $env:GOOS = 'linux'; $env:GOARCH = 'arm'; $env:GOARM = '7'; $env:CGO_ENABLED = '0'
    try {
        Push-Location (Join-Path $Techo5 'echod')
        & $Go build -tags dot,cannoli,brownie,laser -trimpath -ldflags $ldflags -o (Join-Path $out 'echod-arm-laser') ./cmd/echod
        if ($LASTEXITCODE -ne 0) { throw 'daemon build failed' }
        Pop-Location
    } finally {
        $env:GOOS = $null; $env:GOARCH = $null; $env:GOARM = $null; $env:CGO_ENABLED = $null
    }
}
if ($PrebuiltArm64Churro) {
    Write-Host "== using prebuilt echod-arm64-churro (CI, tag $tag)"
    if (-not (Test-Path -LiteralPath $PrebuiltArm64Churro -PathType Leaf)) { throw "prebuilt binary not found: $PrebuiltArm64Churro" }
    & gh attestation verify $PrebuiltArm64Churro --repo HuskerMinion/techo5 --source-ref "refs/tags/$tag" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "$PrebuiltArm64Churro is not attested as built by CI from tag $tag" }
    Assert-PrebuiltIs $PrebuiltArm64Churro 'echod-arm64-churro'
    Copy-Item $PrebuiltArm64Churro (Join-Path $out 'echod-arm64-churro') -Force
} else {
    Write-Host "== building echod-arm64-churro $Version (TECHO5 $commit)"
    $env:GOOS = 'linux'; $env:GOARCH = 'arm64'; $env:CGO_ENABLED = '0'
    try {
        Push-Location (Join-Path $Techo5 'echod')
        & $Go build -tags dot,cannoli,churro -trimpath -ldflags $ldflags -o (Join-Path $out 'echod-arm64-churro') ./cmd/echod
        if ($LASTEXITCODE -ne 0) { throw 'daemon build failed' }
        Pop-Location
    } finally {
        $env:GOOS = $null; $env:GOARCH = $null; $env:CGO_ENABLED = $null
    }
}
if (-not $NoBrownie618) {
    if ($PrebuiltArm64Brownie) {
        Write-Host "== using prebuilt echod-arm64-brownie (CI, tag $tag)"
        if (-not (Test-Path -LiteralPath $PrebuiltArm64Brownie -PathType Leaf)) { throw "prebuilt binary not found: $PrebuiltArm64Brownie" }
        & gh attestation verify $PrebuiltArm64Brownie --repo HuskerMinion/techo5 --source-ref "refs/tags/$tag" | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "$PrebuiltArm64Brownie is not attested as built by CI from tag $tag" }
        Assert-PrebuiltIs $PrebuiltArm64Brownie 'echod-arm64-brownie'
        Copy-Item $PrebuiltArm64Brownie (Join-Path $out 'echod-arm64-brownie') -Force
    } else {
        Write-Host "== building echod-arm64-brownie $Version (TECHO5 $commit)"
        $env:GOOS = 'linux'; $env:GOARCH = 'arm64'; $env:CGO_ENABLED = '0'
        try {
            Push-Location (Join-Path $Techo5 'echod')
            & $Go build -tags dot,cannoli,brownie -trimpath -ldflags $ldflags -o (Join-Path $out 'echod-arm64-brownie') ./cmd/echod
            if ($LASTEXITCODE -ne 0) { throw 'daemon build failed' }
            Pop-Location
        } finally {
            $env:GOOS = $null; $env:GOARCH = $null; $env:CGO_ENABLED = $null
        }
    }
}
$env:GOOS = 'linux'; $env:GOARCH = 'arm'; $env:GOARM = '7'; $env:CGO_ENABLED = '0'
try {
    # btbridge on its own, for the Echo Dot 5th gen's rescue Bluetooth payload: build-cannoli-bt-payload.py and
    # install-cannoli.py read build/btbridge/btbridge, not bin/. The root filesystems run the one inside echod
    # (echod/cmd/internal/multicall), through a hard link.
    $btDir = Join-Path (Join-Path $root 'build') 'btbridge'
    New-Item -ItemType Directory -Force -Path $btDir | Out-Null
    Push-Location (Join-Path $Techo5 'echod')
    & $Go build -trimpath -ldflags '-s -w' -o (Join-Path $btDir 'btbridge') ./cmd/btbridge
    if ($LASTEXITCODE -ne 0) { throw 'btbridge build failed' }
    Pop-Location
    Push-Location $root
    & $Go build -trimpath -ldflags '-s -w' -o (Join-Path (Join-Path $root 'bin') 'wmtup') ./cmd/wmtup
    if ($LASTEXITCODE -ne 0) { throw 'wmtup build failed' }
    # For install-cannoli.py from TWRP and cannoli-boot-default.py; the Echo Dot 5th gen's root filesystem runs
    # the one inside echod.
    & $Go build -trimpath -ldflags '-s -w' -o (Join-Path (Join-Path $root 'bin') 'ubiblock') ./cmd/ubiblock
    if ($LASTEXITCODE -ne 0) { throw 'ubiblock build failed' }
    Pop-Location
} finally {
    $env:GOOS = $null; $env:GOARCH = $null; $env:GOARM = $null; $env:CGO_ENABLED = $null
}

Write-Host "== building vendor-wake helpers (TECHO5 $commit)"
$vwDir = Join-Path (Join-Path $Techo5 'tools') 'vendorwake'
$vwBuild = Join-Path $vwDir 'build.sh'
$vwOut = Join-Path $vwDir 'out'
$pryonOut = Join-Path (Join-Path $root 'bin') 'pryon_stream'
$vwExecOut = Join-Path (Join-Path $root 'bin') 'vendorwake-exec'
if (-not (Test-Path (Join-Path $vwDir 'pryon_stream.c'))) {
    throw "no vendor-wake helper source at ${vwDir}: update the TECHO5 checkout"
}
if ($IsLinux) {
    $prevNdk = $env:NDK
    $env:NDK = $Ndk
    try {
        & bash $vwBuild
        if ($LASTEXITCODE -ne 0) { throw "vendor-wake helper build failed (Android NDK is required; set NDK or pass -Ndk)" }
    } finally {
        $env:NDK = $prevNdk
    }
    Copy-Item (Join-Path $vwOut 'pryon_stream') $pryonOut -Force
    Copy-Item (Join-Path $vwOut 'vendorwake-exec') $vwExecOut -Force
    foreach ($f in 'vendorwake.wasm.gz', 'wasm_exec.js') { Copy-Item (Join-Path $vwOut $f) (Join-Path (Join-Path $root 'bin') $f) -Force }
} else {
    $hostTag = if ($IsMacOS) { 'darwin-x86_64' } else { 'windows-x86_64' }
    $toolchain = Join-Path (Join-Path (Join-Path (Join-Path $Ndk 'toolchains') 'llvm') 'prebuilt') (Join-Path $hostTag 'bin')
    $cc = Join-Path $toolchain $(if ($IsMacOS) { 'armv7a-linux-androideabi21-clang' } else { 'armv7a-linux-androideabi21-clang.cmd' })
    $strip = Join-Path $toolchain $(if ($IsMacOS) { 'llvm-strip' } else { 'llvm-strip.exe' })
    if (-not (Test-Path $cc)) {
        throw "Android NDK clang not found at ${cc} (set NDK or pass -Ndk; vendor-wake helpers are required)"
    }
    if (-not (Test-Path $strip)) {
        throw "Android NDK llvm-strip not found at ${strip} (set NDK or pass -Ndk)"
    }
    New-Item -ItemType Directory -Force $vwOut | Out-Null
    $pryonBuilt = Join-Path $vwOut 'pryon_stream'
    $execBuilt = Join-Path $vwOut 'vendorwake-exec'
    & $cc -Wall -Wextra -O2 -fPIE -pie -o $pryonBuilt (Join-Path $vwDir 'pryon_stream.c') -ldl
    if ($LASTEXITCODE -ne 0) { throw 'pryon_stream build failed' }
    & $strip --strip-all $pryonBuilt
    if ($LASTEXITCODE -ne 0) { throw 'pryon_stream strip failed' }
    $env:GOOS = 'linux'; $env:GOARCH = 'arm'; $env:GOARM = '7'; $env:CGO_ENABLED = '0'
    try {
        Push-Location (Join-Path $Techo5 'echod')
        # Built for size, with the flags TECHO5's tools/vendorwake/build-exec.sh uses (build.sh above runs it).
        $execFlags = @(Get-Content (Join-Path $vwDir 'exec-flags.txt') -ErrorAction Stop | Where-Object { $_ })
        & $Go build -trimpath -ldflags '-s -w' @execFlags -o $execBuilt ./cmd/vendorwake-exec
        if ($LASTEXITCODE -ne 0) { throw 'vendorwake-exec build failed' }
        Pop-Location
    } finally {
        $env:GOOS = $null; $env:GOARCH = $null; $env:GOARM = $null; $env:CGO_ENABLED = $null
    }
    # The setup page's reader: the same extractor as WebAssembly, read in the owner's browser.
    $wasmBuilt = Join-Path $vwOut 'vendorwake.wasm'
    $env:GOOS = 'js'; $env:GOARCH = 'wasm'; $env:CGO_ENABLED = '0'
    try {
        Push-Location (Join-Path $Techo5 'echod')
        & $Go build -trimpath -ldflags '-s -w' -o $wasmBuilt ./cmd/vendorwake-wasm
        if ($LASTEXITCODE -ne 0) { throw 'vendorwake-wasm build failed' }
        Pop-Location
    } finally {
        $env:GOOS = $null; $env:GOARCH = $null; $env:CGO_ENABLED = $null
    }
    $wasmBytes = [IO.File]::ReadAllBytes($wasmBuilt)
    $gzOut = [IO.File]::Create((Join-Path (Join-Path $root 'bin') 'vendorwake.wasm.gz'))
    try {
        $gz = New-Object IO.Compression.GZipStream($gzOut, [IO.Compression.CompressionLevel]::Optimal)
        $gz.Write($wasmBytes, 0, $wasmBytes.Length); $gz.Dispose()
    } finally { $gzOut.Dispose() }
    Copy-Item (Join-Path (& $Go env GOROOT) 'lib/wasm/wasm_exec.js') (Join-Path (Join-Path $root 'bin') 'wasm_exec.js') -Force
    Copy-Item $pryonBuilt $pryonOut -Force
    Copy-Item $execBuilt $vwExecOut -Force
}

Write-Host "== root filesystem"
$rootfs = Join-Path $out "techo5-dot-rootfs-$Version.tar.gz"
& $py (Join-Path (Join-Path (Join-Path $root 'tools') 'linux') 'build-dot-rootfs.py') --daemon (Join-Path $out 'echod-arm-dot') --pryon-stream $pryonOut --vendorwake-exec $vwExecOut --release $Version --inputs $Inputs --bluealsa $Bluealsa --out $rootfs
if ($LASTEXITCODE -ne 0) { throw 'building the root filesystem failed' }
# The root filesystem records which release it is, and that is what a Dot reports as running once it
# boots. Home Assistant compares it against what the manifest offers and shows an update whenever the
# two differ, so a disagreement here becomes a card no install clears. Proved on the tarball that was
# just built, as the Spot's release does, rather than on somebody's unit.
$release = (& tar -xzOf $rootfs ./etc/techo5-release) -join ''
if ($release -notmatch "techo5-dot $([regex]::Escape($Version)) ") { throw "the root filesystem says '$release', not $Version" }
# AirPlay 2: build-dot-rootfs.py adds its receiver and nqptp only when bin/ has both, so a worktree without them
# copied in would ship the classic receiver alone.
$inRootfs = @(& tar -tzf $rootfs) -replace '^\./', ''
if ($inRootfs -notcontains 'usr/local/bin/techo5-librespot') { throw "$rootfs has no usr/local/bin/techo5-librespot: copy bin/techo5-librespot-arm from techo5 into bin/techo5-librespot" }
foreach ($b in 'techo5-shairport-sync', 'techo5-nqptp') {
    if ($inRootfs -notcontains "usr/local/bin/$b") { throw "$rootfs has no usr/local/bin/${b}: copy bin/$b-arm from techo5 (tools/linux/build-shairport-sync.sh) into bin/$b" }
}
foreach ($h in 'pryon_stream', 'vendorwake-exec') {
    if ($inRootfs -notcontains "usr/local/lib/techo5/$h") { throw "$rootfs has no usr/local/lib/techo5/${h}" }
}
if ($inRootfs -notcontains 'usr/local/sbin/techo5-vendor-wake-adopt') { throw "$rootfs has no usr/local/sbin/techo5-vendor-wake-adopt" }
$rootfsDonut = Join-Path $out "techo5-donut-rootfs-$Version.tar.gz"
& $py (Join-Path (Join-Path (Join-Path $root 'tools') 'linux') 'build-dot-rootfs.py') --board donut --daemon (Join-Path $out 'echod-arm-donut') --pryon-stream $pryonOut --vendorwake-exec $vwExecOut --release $Version --inputs $Inputs --bluealsa $Bluealsa --wpa-supplicant $WpaSupplicant --bt-modules $BtModules --crumpet-bt-modules $CrumpetBtModules --out $rootfsDonut
if ($LASTEXITCODE -ne 0) { throw 'building the Echo Dot 3 root filesystem failed' }
$release = (& tar -xzOf $rootfsDonut ./etc/techo5-release) -join ''
if ($release -notmatch "techo5-donut $([regex]::Escape($Version)) ") { throw "the Echo Dot 3 root filesystem says '$release', not $Version" }
# And AirPlay 2 there too.
$inDonut = @(& tar -tzf $rootfsDonut) -replace '^\./', ''
if ($inDonut -notcontains 'usr/local/bin/techo5-librespot') { throw "$rootfsDonut has no usr/local/bin/techo5-librespot: copy bin/techo5-librespot-arm from techo5 into bin/techo5-librespot" }
foreach ($b in 'techo5-shairport-sync', 'techo5-nqptp') {
    if ($inDonut -notcontains "usr/local/bin/$b") { throw "$rootfsDonut has no usr/local/bin/${b}: copy bin/$b-arm from techo5 (tools/linux/build-shairport-sync.sh) into bin/$b" }
}
foreach ($h in 'pryon_stream', 'vendorwake-exec') {
    if ($inDonut -notcontains "usr/local/lib/techo5/$h") { throw "$rootfsDonut has no usr/local/lib/techo5/${h}" }
}
# The mark the 2019 Echo Dot 3rd gen looks for before it installs a release (TECHO5 boardfit_linux.go).
if ($inDonut -notcontains 'etc/techo5/boards/crumpet') { throw "$rootfsDonut has no etc/techo5/boards/crumpet: the 2019 Echo Dot 3rd gen would refuse it" }
if ($inDonut -notcontains 'usr/local/sbin/techo5-vendor-wake-adopt') { throw "$rootfsDonut has no usr/local/sbin/techo5-vendor-wake-adopt" }
# Its Bluetooth stack: without these modules that one has no Bluetooth audio, and nothing would say so here.
foreach ($m in 'cmac', 'bluetooth', 'hci_vhci', 'rfcomm') {
    if ($inDonut -notcontains "usr/lib/techo5/modules/crumpet/$m.ko") { throw "$rootfsDonut has no usr/lib/techo5/modules/crumpet/$m.ko" }
}
Copy-Item -Force $BtModulesSource (Join-Path $out 'techo5-donut-bt-modules-source.tar.xz')
Copy-Item -Force $CrumpetBtModulesSource (Join-Path $out 'techo5-crumpet-bt-modules-source.tar.xz')
$rootfsPascal = Join-Path $out "techo5-pascal-rootfs-$Version.tar.gz"
$pascalArgs = @()
$pascalNames = @()
$pascalDeltas = @()
if (-not $NoPascal) {
    & $py (Join-Path (Join-Path (Join-Path $root 'tools') 'linux') 'build-dot-rootfs.py') --board pascal --daemon (Join-Path $out 'echod-arm-pascal') --pryon-stream $pryonOut --vendorwake-exec $vwExecOut --release $Version --inputs $Inputs --bluealsa $Bluealsa --wpa-supplicant $WpaSupplicant --crumpet-bt-modules $CrumpetBtModules --out $rootfsPascal
    if ($LASTEXITCODE -ne 0) { throw 'building the Echo 3rd gen root filesystem failed' }
    $release = (& tar -xzOf $rootfsPascal ./etc/techo5-release) -join ''
    if ($release -notmatch "techo5-pascal $([regex]::Escape($Version)) ") { throw "the Echo 3rd gen root filesystem says '$release', not $Version" }
    $inPascal = @(& tar -tzf $rootfsPascal) -replace '^\./', ''
    $wantPascal = @('usr/local/bin/techo5-librespot', 'usr/local/bin/techo5-shairport-sync', 'usr/local/bin/techo5-nqptp',
        'usr/local/lib/techo5/pryon_stream', 'usr/local/lib/techo5/vendorwake-exec', 'usr/local/sbin/techo5-vendor-wake-adopt',
        'etc/techo5/boards/pascal') # the mark install-pascal.py looks for
    $wantPascal += 'cmac', 'bluetooth', 'hci_vhci', 'rfcomm' | ForEach-Object { "usr/lib/techo5/modules/crumpet/$_.ko" }
    foreach ($f in $wantPascal) { if ($inPascal -notcontains $f) { throw "$rootfsPascal has no $f" } }
    # The 2019 Echo Dot 3rd gen must go on refusing it: the daemon in it drives another speaker.
    if ($inPascal -contains 'etc/techo5/boards/crumpet') { throw "$rootfsPascal says it is for the 2019 Echo Dot 3rd gen too" }
    $pascalNames = @('echod-arm-pascal', "techo5-pascal-rootfs-$Version.tar.gz", "techo5-pascal-files-$Version.idx.gz", "techo5-pascal-files-$Version.pack")
    $pascalArgs = @('-arm-pascal', (Join-Path $out 'echod-arm-pascal'), '-rootfs-arm-pascal', $rootfsPascal,
        '-delta', "arm-pascal=$(Join-Path $out $pascalNames[2]),$(Join-Path $out $pascalNames[3])")
    $pascalDeltas = @(, @('arm-pascal', 'pascal', $rootfsPascal))
}
$rootfsCannoli = Join-Path $out "techo5-cannoli-rootfs-$Version.tar.gz"
& $py (Join-Path (Join-Path (Join-Path $root 'tools') 'linux') 'build-dot-rootfs.py') --board cannoli --daemon (Join-Path $out 'echod-arm-cannoli') --pryon-stream $pryonOut --vendorwake-exec $vwExecOut --release $Version --inputs $Inputs --bluealsa $Bluealsa --wpa-supplicant $WpaSupplicant --bt-modules $CannoliBtModules --hwfixup $CannoliHwfixup --librespot $LibrespotSmall --out $rootfsCannoli
if ($LASTEXITCODE -ne 0) { throw 'building the Echo Dot 5 root filesystem failed' }
$release = (& tar -xzOf $rootfsCannoli ./etc/techo5-release) -join ''
if ($release -notmatch "techo5-cannoli $([regex]::Escape($Version)) ") { throw "the Echo Dot 5 root filesystem says '$release', not $Version" }
$inCannoli = @(& tar -tzf $rootfsCannoli) -replace '^\./', ''
foreach ($b in 'techo5-shairport-sync', 'techo5-nqptp', 'techo5-librespot', 'ubiblock') {
    if ($inCannoli -notcontains "usr/local/bin/$b") { throw "$rootfsCannoli has no usr/local/bin/${b}" }
}
foreach ($h in 'pryon_stream', 'vendorwake-exec') {
    if ($inCannoli -notcontains "usr/local/lib/techo5/$h") { throw "$rootfsCannoli has no usr/local/lib/techo5/${h}" }
}
if ($inCannoli -notcontains 'usr/local/sbin/techo5-vendor-wake-adopt') { throw "$rootfsCannoli has no usr/local/sbin/techo5-vendor-wake-adopt" }
# install-cannoli.py takes the module from here (ROOTFS_HWFIXUP).
if ($inCannoli -notcontains 'usr/lib/techo5/modules/cannoli_hwfixup.ko') { throw "$rootfsCannoli has no usr/lib/techo5/modules/cannoli_hwfixup.ko" }
Copy-Item -Force $CannoliBtModulesSource (Join-Path $out 'techo5-cannoli-bt-modules-source.tar.xz')
$rootfsBrownie = Join-Path $out "techo5-brownie-rootfs-$Version.tar.gz"
& $py (Join-Path (Join-Path (Join-Path $root 'tools') 'linux') 'build-dot-rootfs.py') --board brownie --bt-modules $BrownieBtModules --daemon (Join-Path $out 'echod-arm-brownie') --pryon-stream $pryonOut --vendorwake-exec $vwExecOut --release $Version --inputs $Inputs --bluealsa $Bluealsa --wpa-supplicant $WpaSupplicant --librespot $LibrespotSmall --out $rootfsBrownie
if ($LASTEXITCODE -ne 0) { throw 'building the Echo Dot 4 root filesystem failed' }
$release = (& tar -xzOf $rootfsBrownie ./etc/techo5-release) -join ''
if ($release -notmatch "techo5-brownie $([regex]::Escape($Version)) ") { throw "the Echo Dot 4 root filesystem says '$release', not $Version" }
$inBrownie = @(& tar -tzf $rootfsBrownie) -replace '^\./', ''
# Exactly the modules whose source ships beside them, Bluetooth's and t5_dsphold: none missing, and no other kernel
# module (the unit's own Wi-Fi/Bluetooth driver is Amazon's and MediaTek's).
$wantKo = @(($brownieBt + 't5_dsphold') | ForEach-Object { "usr/lib/techo5/modules/$_.ko" })
$koInBrownie = @($inBrownie | Where-Object { $_ -match '\.ko$' })
if (Compare-Object $wantKo $koInBrownie) { throw "$rootfsBrownie carries these kernel modules: $($koInBrownie -join ', '), not $($wantKo -join ', ')" }
if ($inBrownie -notcontains 'usr/lib/techo5/modules/load-order') { throw "$rootfsBrownie has no usr/lib/techo5/modules/load-order: Bluetooth would not start" }
Copy-Item -Force $BrownieBtModulesSource (Join-Path $out 'techo5-brownie-bt-modules-source.tar.xz')
# Brownie carries mtd-utils-ubi (packages-brownie.txt) for ubiblock and ubiupdatevol, not cmd/ubiblock.
foreach ($b in 'techo5-shairport-sync', 'techo5-nqptp', 'techo5-librespot') {
    if ($inBrownie -notcontains "usr/local/bin/$b") { throw "$rootfsBrownie has no usr/local/bin/${b}" }
}
foreach ($h in 'pryon_stream', 'vendorwake-exec') {
    if ($inBrownie -notcontains "usr/local/lib/techo5/$h") { throw "$rootfsBrownie has no usr/local/lib/techo5/${h}" }
}
if ($inBrownie -notcontains 'usr/local/sbin/techo5-vendor-wake-adopt') { throw "$rootfsBrownie has no usr/local/sbin/techo5-vendor-wake-adopt" }
$treeBrownie = Get-TreeFlashBytes $rootfsBrownie
$brownie618Args = @()
$brownie618Names = @()
if (-not $NoBrownie618) {
    # Linux 6.18: the tarball is only the way to the image, which is what a slot there holds, so it is not published.
    $rootfsBrownie618Tar = Join-Path $out "brownie618-rootfs-$Version.tar.gz"
    & $py (Join-Path (Join-Path (Join-Path $root 'tools') 'linux') 'build-dot-rootfs.py') --board brownie618 --daemon (Join-Path $out 'echod-arm64-brownie') --pryon-stream $pryonOut --vendorwake-exec $vwExecOut --release $Version --inputs $InputsChurro --librespot $LibrespotSmall --out $rootfsBrownie618Tar
    if ($LASTEXITCODE -ne 0) { throw 'building the Echo Dot 4 6.18 root filesystem failed' }
    $release = (& tar -xzOf $rootfsBrownie618Tar ./etc/techo5-release) -join ''
    if ($release -notmatch "techo5-brownie $([regex]::Escape($Version)) ") { throw "the Echo Dot 4 6.18 root filesystem says '$release', not $Version" }
    $inBrownie618 = @(& tar -tzf $rootfsBrownie618Tar) -replace '^\./', ''
    foreach ($b in 'techo5-shairport-sync', 'techo5-nqptp', 'techo5-librespot') {
        if ($inBrownie618 -notcontains "usr/local/bin/$b") { throw "$rootfsBrownie618Tar has no usr/local/bin/${b}" }
    }
    foreach ($h in 'pryon_stream', 'vendorwake-exec') {
        if ($inBrownie618 -notcontains "usr/local/lib/techo5/$h") { throw "$rootfsBrownie618Tar has no usr/local/lib/techo5/${h}" }
    }
    if ($inBrownie618 -notcontains 'usr/local/sbin/techo5-vendor-wake-adopt') { throw "$rootfsBrownie618Tar has no usr/local/sbin/techo5-vendor-wake-adopt" }
    $koInBrownie618 = @($inBrownie618 | Where-Object { $_ -match '\.ko$' })
    if ($koInBrownie618.Count) { throw "$rootfsBrownie618Tar carries kernel modules ($($koInBrownie618 -join ', ')), but its kernel has every driver built in" }
    $rootfsBrownie618 = Join-Path $out "techo5-brownie618-rootfs-$Version.sqfs"
    # The lowest kernel ABI the image boots on: build.sh's T5_KERNEL_ABI.
    $abiBrownie618 = 1
    Invoke-LinuxPython @((ConvertTo-LinuxPath (Join-Path (Join-Path (Join-Path $root 'tools') 'linux') 'mkimage-brownie618.py')), (ConvertTo-LinuxPath $rootfsBrownie618Tar), '-o', "$(ConvertTo-LinuxPath $out)/techo5-brownie618-rootfs-$Version.sqfs", '--min-kernel-abi', "$abiBrownie618")
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $rootfsBrownie618 -PathType Leaf)) { throw 'making the Echo Dot 4 6.18 image failed' }
    $treeBrownie618 = Get-TreeFlashBytes $rootfsBrownie618Tar
    $fitBrownie618 = Join-Path $out "techo5-boot-brownie618-$Version.fit"
    $sourceBrownie618 = Join-Path $out 'linux-6.18.56-techo5-mt8512-source.tar.xz'
    Copy-Item -Force $Brownie618BootFit $fitBrownie618
    Copy-Item -Force $Brownie618KernelSource $sourceBrownie618
    $brownie618Args = @('-arm64-brownie', (Join-Path $out 'echod-arm64-brownie'), '-rootfs-arm64-brownie618', $rootfsBrownie618,
        '-brownie618-min-kernel-abi', "$abiBrownie618", '-brownie618-tree-flash-bytes', $treeBrownie618,
        '-asset', $fitBrownie618, '-asset', $sourceBrownie618)
    $brownie618Names = @('echod-arm64-brownie', "techo5-brownie618-rootfs-$Version.sqfs", "techo5-boot-brownie618-$Version.fit", 'linux-6.18.56-techo5-mt8512-source.tar.xz')
}
$rootfsLaser = Join-Path $out "techo5-laser-rootfs-$Version.tar.gz"
& $py (Join-Path (Join-Path (Join-Path $root 'tools') 'linux') 'build-dot-rootfs.py') --board laser --bt-modules $BrownieBtModules --ndk $Ndk --daemon (Join-Path $out 'echod-arm-laser') --pryon-stream $pryonOut --vendorwake-exec $vwExecOut --release $Version --inputs $Inputs --bluealsa $Bluealsa --wpa-supplicant $WpaSupplicant --out $rootfsLaser
if ($LASTEXITCODE -ne 0) { throw 'building the Echo 4th gen root filesystem failed' }
$release = (& tar -xzOf $rootfsLaser ./etc/techo5-release) -join ''
if ($release -notmatch "techo5-laser $([regex]::Escape($Version)) ") { throw "the Echo 4th gen root filesystem says '$release', not $Version" }
$inLaser = @(& tar -tzf $rootfsLaser) -replace '^\./', ''
# The Echo Dot 4th gen's Bluetooth modules, which fit this kernel too (build-brownie-bt-modules.sh compares every
# import with it), and t5_dsphold: none missing, and no other. Their source ships above.
$wantKoLaser = @(($brownieBt + 't5_dsphold') | ForEach-Object { "usr/lib/techo5/modules/$_.ko" })
$koInLaser = @($inLaser | Where-Object { $_ -match '\.ko$' })
if (Compare-Object $wantKoLaser $koInLaser) { throw "$rootfsLaser carries these kernel modules: $($koInLaser -join ', '), not $($wantKoLaser -join ', ')" }
if ($inLaser -notcontains 'usr/lib/techo5/modules/load-order') { throw "$rootfsLaser has no usr/lib/techo5/modules/load-order: Bluetooth would not start" }
foreach ($b in 'techo5-shairport-sync', 'techo5-nqptp', 'techo5-librespot') {
    if ($inLaser -notcontains "usr/local/bin/$b") { throw "$rootfsLaser has no usr/local/bin/${b}" }
}
foreach ($h in 'pryon_stream', 'vendorwake-exec') {
    if ($inLaser -notcontains "usr/local/lib/techo5/$h") { throw "$rootfsLaser has no usr/local/lib/techo5/${h}" }
}
if ($inLaser -notcontains 'usr/local/sbin/techo5-vendor-wake-adopt') { throw "$rootfsLaser has no usr/local/sbin/techo5-vendor-wake-adopt" }
$rootfsChurro = Join-Path $out "techo5-churro-rootfs-$Version.tar.gz"
& $py (Join-Path (Join-Path (Join-Path $root 'tools') 'linux') 'build-dot-rootfs.py') --board churro --daemon (Join-Path $out 'echod-arm64-churro') --pryon-stream $pryonOut --vendorwake-exec $vwExecOut --release $Version --inputs $InputsChurro --out $rootfsChurro
if ($LASTEXITCODE -ne 0) { throw 'building the Echo Pop root filesystem failed' }
$release = (& tar -xzOf $rootfsChurro ./etc/techo5-release) -join ''
if ($release -notmatch "techo5-churro $([regex]::Escape($Version)) ") { throw "the Echo Pop root filesystem says '$release', not $Version" }
$inChurro = @(& tar -tzf $rootfsChurro) -replace '^\./', ''
foreach ($f in 'usr/local/bin/echod', 'bin/busybox.static', 'etc/techo5/boot.sh', 'usr/local/sbin/slotctl', 'lib/firmware/mediatek/mt7663pr2h.bin') {
    if ($inChurro -notcontains $f) { throw "$rootfsChurro has no $f" }
}
# AirPlay 2 (64-bit, from bin/techo5-shairport-sync-arm64 and bin/techo5-nqptp-arm64: techo5's
# build-shairport-sync.sh -a arm64) and Spotify Connect (the 32-bit bin/techo5-librespot).
foreach ($b in 'techo5-shairport-sync', 'techo5-nqptp', 'techo5-librespot') {
    if ($inChurro -notcontains "usr/local/bin/$b") { throw "$rootfsChurro has no usr/local/bin/${b}" }
}
# Amazon's wake engine helpers (32-bit too) and the script that copies the engine from the Pop's own Fire OS.
foreach ($h in 'pryon_stream', 'vendorwake-exec', 'vendorwake.wasm.gz', 'wasm_exec.js') {
    if ($inChurro -notcontains "usr/local/lib/techo5/$h") { throw "$rootfsChurro has no usr/local/lib/techo5/${h}" }
}
if ($inChurro -notcontains 'usr/local/sbin/techo5-vendor-wake-adopt') { throw "$rootfsChurro has no usr/local/sbin/techo5-vendor-wake-adopt" }
# Every driver is in the Pop's own kernel: a module here would be one built for another board's.
$koInChurro = @($inChurro | Where-Object { $_ -match '\.ko$' })
if ($koInChurro.Count) { throw "$rootfsChurro carries kernel modules ($($koInChurro -join ', ')), but the Echo Pop's kernel has every driver built in" }

# The Echo Plus 2nd gen: build-lidar.sh's files, once they are proved to be this version's, whole, and built
# around the daemon CI attested. Its source is beside its GPL-2.0 kernel and U-Boot, or nothing is released.
$lidarArgs = @()
$lidarNames = @()
if (-not $NoLidar) {
    Write-Host "== the Echo Plus 2nd gen's files (tools/linux/build-lidar.sh)"
    if (-not (Test-Path -LiteralPath $PrebuiltArm64Lidar -PathType Leaf)) { throw "prebuilt binary not found: $PrebuiltArm64Lidar" }
    & gh attestation verify $PrebuiltArm64Lidar --repo HuskerMinion/techo5 --source-ref "refs/tags/$tag" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "$PrebuiltArm64Lidar is not attested as built by CI from tag $tag" }
    Assert-PrebuiltIs $PrebuiltArm64Lidar 'echod-arm64-lidar'
    & $py (Join-Path (Join-Path (Join-Path (Join-Path $root 'tools') 'linux') 'lidar') 'check-release.py') $LidarRelease $Version $PrebuiltArm64Lidar
    if ($LASTEXITCODE -ne 0) { throw "$LidarRelease is not the Echo Plus 2nd gen's release files for $Version" }
    Copy-Item $PrebuiltArm64Lidar (Join-Path $out 'echod-arm64-lidar') -Force
    $lidarNames = @("techo5-lidar-rootfs-$Version.tar.gz", "techo5-lidar-system-$Version.ext4.gz", "techo5-lidar-uboot-$Version.img",
        'techo5-lidar-source.tar.xz', "techo5-lidar-inputs-$Version.tar")
    foreach ($n in $lidarNames) { Copy-Item -LiteralPath (Join-Path $LidarRelease $n) (Join-Path $out $n) -Force }
    # The installer takes the system image and U-Boot only as the signed manifest names them.
    $lidarArgs = @('-arm64-lidar', (Join-Path $out 'echod-arm64-lidar'), '-rootfs-arm64-lidar', (Join-Path $out "techo5-lidar-rootfs-$Version.tar.gz"),
        '-asset', (Join-Path $out "techo5-lidar-system-$Version.ext4.gz"), '-asset', (Join-Path $out "techo5-lidar-uboot-$Version.img"),
        '-asset', (Join-Path $out 'techo5-lidar-source.tar.xz'))
    $lidarNames += 'echod-arm64-lidar'
}

Write-Host "== delta packs: the Echo Dot 4th and 5th gen, and the 2019 Echo Dot 3rd gen, fetch only the files that changed (the Echo 3rd gen too)"
# Each regular file of the root filesystem compressed alone, and the index naming them (TECHO5 cmd/mkpack).
# mkmanifest makes the index again from the tarball below and refuses to sign a pair that differs.
$deltaCannoli = @((Join-Path $out "techo5-cannoli-files-$Version.idx.gz"), (Join-Path $out "techo5-cannoli-files-$Version.pack"))
$deltaBrownie = @((Join-Path $out "techo5-brownie-files-$Version.idx.gz"), (Join-Path $out "techo5-brownie-files-$Version.pack"))
# The 2019 Echo Dot 3rd gen (crumpet) runs the Dot 3's root filesystem from NAND with no room for the tarball beside
# two slots. The 2018 one and the Echo Input take the tarball as before (TECHO5 deltaBoard).
$deltaDonut = @((Join-Path $out "techo5-donut-files-$Version.idx.gz"), (Join-Path $out "techo5-donut-files-$Version.pack"))
Push-Location (Join-Path $Techo5 'echod')
foreach ($d in @(@('arm-cannoli', $rootfsCannoli), @('arm-brownie', $rootfsBrownie), @('arm-donut', $rootfsDonut)) + @($pascalDeltas | ForEach-Object { , @($_[0], $_[2]) })) {
    & $Go run ./cmd/mkpack -board $d[0] -version $Version -rootfs $d[1] -out-dir $out
    if ($LASTEXITCODE -ne 0) { Pop-Location; throw "mkpack failed for $($d[0])" }
}
Pop-Location

Write-Host "== Bluetooth kernel, rescue packages and checksums"
Copy-Item -Force $Kernel (Join-Path $out 'techo5-dot-kernel-bt.zImage-dtb')
Copy-Item -Force $KernelRadar (Join-Path $out 'techo5-dot-kernel-bt-radar.zImage-dtb')
Copy-Item -Force $KernelRadar61 (Join-Path $out 'techo5-dot-kernel-61-radar.zImage-dtb')
Copy-Item -Force $KernelRadar61Source (Join-Path $out 'techo5-dot-kernel-61-radar-source.tar.xz')
Copy-Item -Force $ChurroBootFit (Join-Path $out 'boot-churro-techo5.fit')
Copy-Item -Force $ChurroFlashFit (Join-Path $out 'boot-churro-flash.fit')
Copy-Item -Force $ChurroKernelSource (Join-Path $out 'linux-6.18.56-techo5-mt8519-source.tar.xz')
$apks = Get-ChildItem (Join-Path (Join-Path $Inputs 'apks-dot') '*.apk')
if (-not $apks) { throw "no rescue packages in $(Join-Path $Inputs 'apks-dot')" }
Push-Location (Join-Path $Inputs 'apks-dot')
tar -cf (Join-Path $out 'techo5-dot-rescue-apks.tar') ($apks | ForEach-Object { $_.Name })
if ($LASTEXITCODE -ne 0) { Pop-Location; throw 'packing the rescue packages failed' }
Pop-Location

Write-Host "== signed manifest"
Push-Location (Join-Path $Techo5 'echod')
$from = "https://github.com/$repo/releases/download/$tag"
& $Go run ./cmd/mkmanifest -version $Version -title "TECHO5 Dot $Version" -notes $Notes `
    -release-url "https://github.com/$repo/releases/tag/$tag" -from $from `
    -arm-dot (Join-Path $out 'echod-arm-dot') -rootfs-arm-dot $rootfs `
    -arm-donut (Join-Path $out 'echod-arm-donut') -rootfs-arm-donut $rootfsDonut `
    -arm-cannoli (Join-Path $out 'echod-arm-cannoli') -rootfs-arm-cannoli $rootfsCannoli `
    -arm-brownie (Join-Path $out 'echod-arm-brownie') -rootfs-arm-brownie $rootfsBrownie -brownie-tree-flash-bytes $treeBrownie @brownie618Args `
    -arm-laser (Join-Path $out 'echod-arm-laser') -rootfs-arm-laser $rootfsLaser `
    -delta "arm-cannoli=$($deltaCannoli[0]),$($deltaCannoli[1])" -delta "arm-brownie=$($deltaBrownie[0]),$($deltaBrownie[1])" `
    -delta "arm-donut=$($deltaDonut[0]),$($deltaDonut[1])" `
    -expires $ManifestExpires `
    -arm64-churro (Join-Path $out 'echod-arm64-churro') -rootfs-arm64-churro $rootfsChurro @lidarArgs @pascalArgs `
    -asset (Join-Path $out 'boot-churro-techo5.fit') -asset (Join-Path $out 'boot-churro-flash.fit') `
    -asset (Join-Path $out 'linux-6.18.56-techo5-mt8519-source.tar.xz') `
    -asset (Join-Path $out 'techo5-dot-kernel-bt.zImage-dtb') -asset (Join-Path $out 'techo5-dot-kernel-bt-radar.zImage-dtb') `
    -asset (Join-Path $out 'techo5-dot-kernel-61-radar.zImage-dtb') `
    -asset (Join-Path $out 'techo5-dot-rescue-apks.tar') `
    -out (Join-Path $out 'manifest.json') -sign-key $SignKey
if ($LASTEXITCODE -ne 0) { Pop-Location; throw 'mkmanifest failed' }
Pop-Location
Get-Content (Join-Path $out 'manifest.json')

$names = 'echod-arm-dot', "techo5-dot-rootfs-$Version.tar.gz", 'manifest.json', 'manifest.json.sig', 'techo5-dot-kernel-bt.zImage-dtb', 'techo5-dot-kernel-bt-radar.zImage-dtb', 'techo5-dot-kernel-61-radar.zImage-dtb', 'techo5-dot-kernel-61-radar-source.tar.xz', 'techo5-dot-rescue-apks.tar',
    'echod-arm-donut', "techo5-donut-rootfs-$Version.tar.gz", 'techo5-donut-bt-modules-source.tar.xz', 'techo5-crumpet-bt-modules-source.tar.xz',
    'echod-arm-cannoli', "techo5-cannoli-rootfs-$Version.tar.gz", 'techo5-cannoli-bt-modules-source.tar.xz',
    'echod-arm-brownie', "techo5-brownie-rootfs-$Version.tar.gz", 'techo5-brownie-bt-modules-source.tar.xz',
    "techo5-cannoli-files-$Version.idx.gz", "techo5-cannoli-files-$Version.pack", "techo5-brownie-files-$Version.idx.gz", "techo5-brownie-files-$Version.pack",
    "techo5-donut-files-$Version.idx.gz", "techo5-donut-files-$Version.pack",
    'echod-arm-laser', "techo5-laser-rootfs-$Version.tar.gz",
    'echod-arm64-churro', "techo5-churro-rootfs-$Version.tar.gz", 'boot-churro-techo5.fit', 'boot-churro-flash.fit', 'linux-6.18.56-techo5-mt8519-source.tar.xz'
$names += $brownie618Names
$names += $lidarNames
$names += $pascalNames
if ($ThirdPartySources) {
    Copy-Item $ThirdPartySources (Join-Path $out 'techo5-third-party-sources.tar.gz') -Force
    $names += 'techo5-third-party-sources.tar.gz'
}
# SHA256SUMS: for checking a download by hand. The installer checks the kernels and the rescue packages
# against the signed manifest instead, which names them all: nothing signs this file, so it is no
# check against whoever served the files it describes.
$sums = $names | ForEach-Object { "$((Get-FileHash -Algorithm SHA256 (Join-Path $out $_)).Hash.ToLower())  $_" }
[IO.File]::WriteAllText((Join-Path $out 'SHA256SUMS'), ($sums -join "`n") + "`n")
$assets = ($names + 'SHA256SUMS') | ForEach-Object { Join-Path $out $_ }
if ($DryRun) {
    Write-Host "Dry run: release files are in $out; nothing published."
    return
}
Write-Host "== release $tag on $repo"
$Notes += "`n`nThe Bluetooth kernel (techo5-dot-kernel-bt.zImage-dtb, Linux 3.18.19, GPL-2.0) is built by tools/linux/build-kernel.sh from Amazon's GPL source for the Echo Dot 2nd gen (Echo_Dot_src-6.5.7.1) with the configuration and backports in tools/linux. The Echo 2nd gen's (techo5-dot-kernel-bt-radar.zImage-dtb) is built the same way, by build-kernel.sh --board radar, from Amazon's GPL source for the Echo 2nd gen (Echo_v2_src-6.5.7.1). The Echo 2nd gen's Linux 6.1 kernel (techo5-dot-kernel-61-radar.zImage-dtb, GPL-2.0) is LibreEcho's (https://github.com/aslater3/LibreEcho-Linux, commit 56a648f00166012bb1dce18ef9636adb5c8dcafc) with the patches in tools/linux/kernel-61-patches and the configuration in tools/linux/kernel-61-radar.fragment, built by tools/linux/build-kernel-61.sh. The Echo Dot 3rd gen's Bluetooth modules (bluetooth.ko, hci_vhci.ko, rfcomm.ko, cmac.ko in techo5-donut-rootfs, Linux 4.4.22, GPL-2.0) are built by tools/linux/build-bt-modules.sh from Amazon's GPL source for the Echo Input (Echo_Input_src-6.5.4.7) with the Bluetooth code of the Civil Infrastructure Platform's 4.4 kernel (v4.4.302-cip116) and the other sources it lacks from mainline 4.4.22; their complete source is techo5-donut-bt-modules-source.tar.xz. The 2019 Echo Dot 3rd gen's (the same four in modules/crumpet there, for its 32-bit kernel) are built by tools/linux/build-crumpet-bt-modules.sh from the same sources; their complete source is techo5-crumpet-bt-modules-source.tar.xz.$(if (-not $NoPascal) { " The Echo 3rd gen's root filesystem (techo5-pascal-rootfs) carries the same four, from the same source archive." }) The Echo Dot 5th gen's Bluetooth modules (bluetooth.ko, hci_vhci.ko, rfcomm.ko, ecdh_generic.ko, ecc.ko in techo5-cannoli-rootfs, Linux 5.4.86, GPL-2.0) are built by tools/linux/build-cannoli-bt-modules.sh from Amazon's GPL sources for the Echo Dot 5th gen (Echo_Dot_5th_Gen_src-6.5.7.1-20251027 and Echo_Dot_5th_Gen_src-6.5.5.5-20221208); their complete source is techo5-cannoli-bt-modules-source.tar.xz. The same root filesystem carries cannoli_hwfixup.ko (TECHO5's own, GPL-2.0, tools/linux/cannoli-hwfixup), which turns on the Echo Dot 5th gen's speaker, microphones and light ring; it is built against the same sources by tools/linux/build-cannoli-hwfixup.sh, and its source is in the same archive. The Echo Dot 4th gen's Bluetooth modules (bluetooth.ko, hci_vhci.ko, rfcomm.ko in techo5-brownie-rootfs, Linux 4.9.77, GPL-2.0) are built by tools/linux/build-brownie-bt-modules.sh from Amazon's GPL source for the Echo Dot 4th gen (Echo_Dot_4th_Gen_src-6.5.6.4-20240803) with the Bluetooth code of mainline 4.9.337; the same script builds t5_dsphold.ko (TECHO5's own, GPL-2.0, tools/linux/dsphold), the restart fix for the Echo Dot 4th gen with clock and the Echo 4th gen. The complete source of all four is techo5-brownie-bt-modules-source.tar.xz. Each unit keeps its own kernel, Wi-Fi/Bluetooth driver, and firmware. The Echo 4th gen's root filesystem (techo5-laser-rootfs) is built by build-dot-rootfs.py --board laser and carries the same four modules (bluetooth.ko, hci_vhci.ko, rfcomm.ko, t5_dsphold.ko) as the Echo Dot 4th gen's, from the same source archive. The Echo Pop 1st gen's kernels (boot-churro-techo5.fit and boot-churro-flash.fit, Linux 6.18.56, GPL-2.0) are built by TECHO5's tools/linux/mt8519/kernel/build.sh from mainline Linux 6.18.56 with the patches, device trees and configuration in that folder; their complete source is linux-6.18.56-techo5-mt8519-source.tar.xz.$(if (-not $NoBrownie618) { " The Echo Dot 4th gen's Linux 6.18 kernel (techo5-boot-brownie618-$Version.fit, Linux 6.18.56, GPL-2.0) is built the same way by TECHO5's tools/linux/mt8512/kernel/build.sh; its complete source is linux-6.18.56-techo5-mt8512-source.tar.xz." })$(if (-not $NoLidar) { " The Echo Plus 2nd gen's U-Boot (techo5-lidar-uboot-$Version.img, U-Boot 2026.10) and kernel (Linux 7.3, in techo5-lidar-rootfs and techo5-lidar-system), GPL-2.0, are LeagueRaINi's lidar-mainline (https://github.com/LeagueRaINi/lidar-mainline) with TECHO5's patches and configuration, built by tools/linux/build-lidar.sh; their complete source is techo5-lidar-source.tar.xz." })`n`nEcho Dot 4th gen known limits: with Fire OS kept, Home Assistant updates replace the one slot on userdata in place (no automatic rollback); a Dot 4 installed from this release needs nothing more, one installed before it updates boot_b and stages the new release once with tools/update-boot.py --stage (docs/install-brownie.md). A Dot 4 running TECHO5 only updates A/B with rollback as usual.`n`nEcho 4th gen known limits: sending its sound to a Bluetooth speaker and the Bluetooth proxy have not been tried. The Zigbee and Thread radio is new, off by default, and was tried with one device.`n`nEcho Dot 5th gen with Fire OS kept: updates now run in place. A Dot 5 on dot-v1.0.103 or earlier takes one step from a computer first, tools/update-boot.py --stage with this release's techo5-cannoli-rootfs (docs/install-cannoli.md, Updates with Fire OS kept); after that Home Assistant updates it in place. Its speaker plays Fire OS's own tuning, which the root filesystem adopts from the unit at its first start."
$ghArgs = @('release', 'create', $tag) + $assets + @('--repo', $repo, '--title', "TECHO5 Dot $Version", '--notes', $Notes)
# A version with a suffix (-rc.1, -beta) is a prerelease whether or not -Prerelease was given: GitHub
# otherwise makes it /releases/latest, which is what the installers and every unit's updater follow.
if ($Prerelease -or $Version -match '-') { $ghArgs += '--prerelease' }
& gh @ghArgs
if ($LASTEXITCODE -ne 0) { throw 'gh release create failed' }
# The dev channel moves forward with every release, stable ones too, so it never offers something
# older than a unit already runs: Install then refuses it and the card never clears (techo5 issue #42).
# It never moves back: a stable release after a newer prerelease leaves dev on the prerelease. Its
# manifest names this release's own files, so only the manifest and its signature move.
function Get-VersionRank([string]$v) {
    if ($v -notmatch '^v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.]+))?') { return $null }
    [pscustomobject]@{ Core = [version]"$($Matches[1]).$($Matches[2]).$($Matches[3])"; Pre = $Matches[4] }
}
function Test-VersionNewer([string]$a, [string]$b) {
    $x = Get-VersionRank $a; $y = Get-VersionRank $b
    if (-not $x -or -not $y) { return $true }
    if ($x.Core -ne $y.Core) { return $x.Core -gt $y.Core }
    if (-not $x.Pre) { return [bool]$y.Pre }
    if (-not $y.Pre) { return $false }
    return [string]::CompareOrdinal($x.Pre, $y.Pre) -gt 0
}
$devVersion = $null
try { $devVersion = ((& gh release download dev --repo $repo -p manifest.json -O - 2>$null) -join "`n" | ConvertFrom-Json).version } catch { }
if (-not $devVersion -or (Test-VersionNewer $Version $devVersion)) {
    & gh release upload dev (Join-Path $out 'manifest.json') (Join-Path $out 'manifest.json.sig') --repo $repo --clobber
    if ($LASTEXITCODE -ne 0) { throw "published, but the dev channel was not updated: upload manifest.json and manifest.json.sig to the dev release by hand" }
    Write-Host "dev channel: $Version (was $devVersion)"
} else {
    Write-Host "dev channel left on $devVersion, which is newer than $Version"
}
# What a unit will build from: the published index and pack, downloaded again and rebuilt against the
# tarball built here (mkpack -verify), so a file changed on the way up is found now and not on a unit.
# A directory of its own each time: a download that stops part way must not leave older files to check.
$check = Join-Path $out "published-delta-$([DateTime]::UtcNow.ToString('yyyyMMddHHmmss'))"
if (Test-Path $check) { Remove-Item -Recurse -Force $check }
New-Item -ItemType Directory $check | Out-Null
& gh release download $tag --repo $repo --dir $check -p "techo5-*-files-$Version.*"
if ($LASTEXITCODE -ne 0) { throw "published, but the delta packs could not be downloaded again to check them" }
Push-Location (Join-Path $Techo5 'echod')
foreach ($d in @(@('arm-cannoli', 'cannoli', $rootfsCannoli), @('arm-brownie', 'brownie', $rootfsBrownie), @('arm-donut', 'donut', $rootfsDonut)) + $pascalDeltas) {
    & $Go run ./cmd/mkpack -verify -board $d[0] -version $Version -rootfs $d[2] `
        -index (Join-Path $check "techo5-$($d[1])-files-$Version.idx.gz") -pack (Join-Path $check "techo5-$($d[1])-files-$Version.pack")
    if ($LASTEXITCODE -ne 0) { Pop-Location; throw "published, but the $($d[0]) delta pack does not rebuild the tarball: delete its two files from the release so units fetch the tarball" }
}
Pop-Location
Write-Host "published: https://github.com/$repo/releases/tag/$tag"
