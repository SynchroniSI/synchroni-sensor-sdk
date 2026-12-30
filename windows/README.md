# Windows dongle setup

Open PowerShell 7.3+ with the Visual Studio x64 developer environment active and 7-Zip on PATH. Run the [build script](build_windows_dongle.ps1) from the SDK root.

```powershell
.\windows\build_windows_dongle.ps1
```

The script verifies the pinned inputs, links libwdi with its embedded libusbK payload and checks that the helper exits before elevation when called without arguments. It prints the temporary `Drivers` folder containing the unsigned helper and `Source.zip`. The archive includes the exact C++ source used for the build, the script, dependency archives, notices and relink files.

## One helper for manual claims and Scan

Sign `Synchroni-libusbK.exe` and publish it as SDK asset `libusbk-installer`. Package the same signed build for Recorder under `%ProgramFiles%\Synchroni\Drivers` with admin-only write access. Verify the signature during packaging. Ship only libusbK. The helper always requests `WDI_LIBUSBK` and accepts only approved PnP instances. Reject legacy driver-type and model-only arguments.

Scan checks the machine installation first. Packaged Recorder requires the official signed helper. Scan ignores environment overrides and the manual installer cache.

## Source checkouts

Recorder passes a development path ending in `Synchroni-libusbK.exe` via `windows_installer_path`. When setup is needed and the machine copy is missing, the SDK downloads the unsigned x64 test helper there if absent and verifies it before Windows asks for administrator approval. Scan and Settings submit eligible adapter IDs automatically, with no extra Recorder prompt.

Call `synchroni_sensor_sdk.ensure_libusbk_source_archive(path)` with a path ending in `Source.zip` to prepare the matching source for offline notices. The SDK downloads both files as needed from the [eng-486-usb-test-1 prerelease](https://github.com/SynchroniSI/synchroni-sensor-sdk/releases/tag/eng-486-usb-test-1) and checks their sizes and SHA-256 hashes on every use, including offline. Remove a mismatched file and retry to download a fresh copy.

| File | Bytes | SHA-256 |
| --- | ---: | --- |
| `Synchroni-libusbK.exe` | 2,729,984 | `c2817059dbdd2052ac4c817b2dbb740e58d88d61692159daee1bddaa2912e01c` |
| `Source.zip` | 11,023,171 | `d24b82b3ff86ad5eea55b63e89d6fc693c77548a07bdbb1fe7aac24df75eb288` |

## Driver replacement

Only supported removable BTHUSB or WinUSB radios qualify. Disconnect any configured dongle of the same model first. Manual claims require a single dongle of that model. Scan and Settings automatically resubmit the exact eligible adapter IDs. Windows may request administrator approval for the helper once per model. After elevation, the helper rechecks every matching device and stops for new, missing, configured or ineligible radios. It rejects unapproved siblings, composite devices and internal radios.

Test replacing a working WinUSB binding, cancellation, unplugging during approval and a second scan with two identical radios. Check the libusbK service before connecting. Switching branches does not restore the Windows driver.

## Distribution checklist

Review the [libusbK licensing options](https://github.com/mcuee/libusbk#licensing) and [libwdi library terms](https://github.com/pbatard/libwdi/blob/v1.5.1/COPYING-LGPL) against the exact release payload.

- Record the exact libusbK binary versions and hashes. Check the New BSD option for each file and include its copyright, terms and disclaimer. Review any additional Microsoft files in the payload separately.
- Install a `Source` folder alongside the signed helper under `%ProgramFiles%\Synchroni\Drivers`. Include this helper source, the build instructions, the exact libwdi and embedded installer source, configuration, driver payload manifest, local patches and relink inputs. Keep build keys outside the package. Check this folder and the offline notices in Settings → Adapters & drivers before signing.
- Ship libwdi copyright notices, GPLv3 and LGPLv3 texts. Provide matching source for libwdi, the embedded installer, local changes, this helper and its build inputs so users can rebuild and relink it. Mark changes and keep the source download beside the binaries.
- Verify that the signed package works under Windows driver policy. Confirm approval, cancellation, unplug during setup, two matching dongles, mixed drivers, repeated scans, streaming and a return to the Windows Bluetooth driver on a test PC. A successful helper exit alone does not prove a usable USB route.
