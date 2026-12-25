# Windows dongle setup

Build the helper in an x64 Visual Studio developer prompt. Point `WDI` at a reviewed libwdi 1.5.1 build with its libusbK 3.1.0.0 x64 payload and installer embedded. Link the static library. Use the library sources only, since the example programs have separate terms.

```bat
cl /std:c++17 /EHsc /MT /I"%WDI%\libwdi" Synchroni-libusbK.cpp "%WDI%\x64\Release\lib\libwdi.lib" cfgmgr32.lib setupapi.lib shell32.lib user32.lib ole32.lib advapi32.lib newdev.lib crypt32.lib wintrust.lib shlwapi.lib version.lib /link /MANIFESTUAC:"level='asInvoker' uiAccess='false'"
```

Sign the helper and install it with admin-only write access under `%ProgramFiles%\Synchroni\Drivers`. Verify the signature during packaging. Windows asks for elevation only for this helper. Never use a cached WinUSB binary or an installer path from the environment for scan setup.

## One installer for manual claims and Scan

Publish the signed executable as the Windows SDK asset with ID "libusbk-installer" and filename "Synchroni-libusbK.exe". Use the same build and signature for the Recorder machine installation. Keep the previous WinUSB entry separate for older SDK releases. The new helper accepts only approved PnP instances and always requests WDI_LIBUSBK. Reject the old driver-type and model-only arguments.

## Scan confirmation

Show the name and count of affected radios before requesting administrator approval. Recorder passes only the approved USB instance IDs. The elevated helper checks every matching device a second time and stops if one is new, missing, already set up or ineligible. Windows can ask for administrator approval once per model.

## Distribution checklist

Review the [libusbK licensing options](https://github.com/mcuee/libusbk#licensing) and [libwdi library terms](https://github.com/pbatard/libwdi/blob/v1.5.1/COPYING-LGPL) against the exact release payload.


- Record the exact libusbK binary versions and hashes. Check the New BSD option for each file and include its copyright, terms and disclaimer. Review any additional Microsoft files in the payload separately.
- Install a `Source` folder alongside the signed helper under `%ProgramFiles%\Synchroni\Drivers`. Include this helper source, the build instructions, the exact libwdi and embedded installer source, configuration, driver payload manifest, local patches and relink inputs. Keep build keys outside the package. Check this folder and the offline notices in Settings → Adapters & drivers before signing.
- Ship libwdi copyright notices, GPLv3 and LGPLv3 texts. Provide matching source for libwdi, the embedded installer, local changes, this helper and its build inputs so users can rebuild and relink it. Mark changes and keep the source download beside the binaries.
- Verify that the signed package works under Windows driver policy. Confirm approval, cancellation, unplug during setup, two matching dongles, mixed drivers, repeated scans, streaming and a return to the Windows Bluetooth driver on a test PC. A successful helper exit alone does not prove a usable USB route.
