# Windows dongle setup

Build the helper in an x64 Visual Studio developer prompt. Point `WDI` at a reviewed libwdi 1.5.1 build with its libusbK x64 payload and installer embedded. Link the static library. Use the library sources only, since the example programs have separate terms.

```bat
cl /std:c++17 /EHsc /MT /I"%WDI%\libwdi" Synchroni-libusbK.cpp "%WDI%\x64\Release\lib\libwdi.lib" cfgmgr32.lib setupapi.lib shell32.lib user32.lib ole32.lib advapi32.lib newdev.lib crypt32.lib wintrust.lib shlwapi.lib version.lib /link /MANIFESTUAC:"level='asInvoker' uiAccess='false'"
```

Sign the helper and install it with admin-only write access under `%ProgramFiles%\Synchroni\Drivers`. Verify the signature during packaging. Windows asks for elevation only for this helper. Never use a cached WinUSB binary or an installer path from the environment for scan setup.

## Distribution checklist

Review the [libusbK licensing options](https://github.com/mcuee/libusbk#licensing) and [libwdi library terms](https://github.com/pbatard/libwdi/blob/v1.5.1/COPYING-LGPL) against the exact release payload.


- Record the exact libusbK binary versions and hashes. Check the New BSD option for each file and include its copyright, terms and disclaimer. Review any additional Microsoft files in the payload separately.
- Ship libwdi copyright notices, GPLv3 and LGPLv3 texts. Provide matching source for libwdi, the embedded installer, local changes, this helper and its build inputs so users can rebuild and relink it. Mark changes and keep the source download beside the binaries.
- Verify that the signed package works under Windows driver policy. Confirm approval, cancellation, unplug during setup, two matching dongles, mixed drivers, repeated scans, streaming and a return to the Windows Bluetooth driver on a test PC. A successful helper exit alone does not prove a usable USB route.
