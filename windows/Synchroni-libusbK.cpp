// Build as a standalone x64 helper with libwdi's libusbK payload.
// Run unelevated first. Only this executable requests elevation, never Recorder.
#include <windows.h>
#include <cfgmgr32.h>
#include <shellapi.h>
#include <shlobj.h>
#include <libwdi.h>
#include <cstdio>
#include <filesystem>
#include <string>

namespace fs = std::filesystem;

static int elevate(const wchar_t *instance) {
    wchar_t exe[MAX_PATH];
    const DWORD length = GetModuleFileNameW(nullptr, exe, MAX_PATH);
    if (!length || length >= MAX_PATH)
        return ERROR_BAD_PATHNAME;
    SHELLEXECUTEINFOW launch{sizeof(launch)};
    launch.fMask = SEE_MASK_NOCLOSEPROCESS | SEE_MASK_NOASYNC;
    launch.lpVerb = L"runas";
    launch.lpFile = exe;
    launch.lpParameters = instance;
    launch.nShow = SW_HIDE;
    if (!ShellExecuteExW(&launch))
        return GetLastError();
    DWORD result = ERROR_INSTALL_FAILURE;
    WaitForSingleObject(launch.hProcess, INFINITE);
    GetExitCodeProcess(launch.hProcess, &result);
    CloseHandle(launch.hProcess);
    return result;
}

static bool eligible(const wdi_device_info &device) {
    const unsigned model = (unsigned(device.vid) << 16) | device.pid;
    if (model != 0x23570604 && model != 0x0a120001 && model != 0x10d7b012)
        return false;
    if (!device.device_id || device.is_composite || !device.driver || _stricmp(device.driver, "BTHUSB"))
        return false;

    DEVINST node;
    ULONG policy = 0, size = sizeof(policy);
    return CM_Locate_DevNodeA(&node, device.device_id, CM_LOCATE_DEVNODE_NORMAL) == CR_SUCCESS &&
           CM_Get_DevNode_Registry_PropertyA(node, CM_DRP_REMOVAL_POLICY, nullptr, &policy, &size, 0) == CR_SUCCESS &&
           (policy == CM_REMOVAL_POLICY_EXPECT_ORDERLY_REMOVAL || policy == CM_REMOVAL_POLICY_EXPECT_SURPRISE_REMOVAL);
}

int wmain(int argc, wchar_t **argv) {
    if (argc != 2 || !*argv[1] || wcspbrk(argv[1], L" \t\r\n\""))
        return ERROR_INVALID_PARAMETER;

    char instance[MAX_DEVICE_ID_LEN];
    if (!WideCharToMultiByte(CP_UTF8, 0, argv[1], -1, instance, sizeof(instance), nullptr, nullptr))
        return ERROR_INVALID_PARAMETER;
    if (_strnicmp(instance, "USB\\VID_", 8) != 0)
        return ERROR_INVALID_PARAMETER;
    if (!IsUserAnAdmin())
        return elevate(argv[1]);

    if (!wdi_is_driver_supported(WDI_LIBUSBK, nullptr))
        return ERROR_NOT_SUPPORTED;

    // Recheck after UAC. Driver matching can affect every connected radio with this hardware ID.
    wdi_options_create_list options{};
    options.list_all = TRUE;
    wdi_device_info *list = nullptr, *target = nullptr;
    if (wdi_create_list(&list, &options) != WDI_SUCCESS)
        return ERROR_DEVICE_NOT_CONNECTED;
    for (auto *item = list; item; item = item->next)
        if (item->device_id && !_stricmp(item->device_id, instance))
            target = item;
    if (!target || !eligible(*target))
        return ERROR_NOT_SUPPORTED;

    unsigned count = 0;
    for (auto *item = list; item; item = item->next) {
        if (item->vid != target->vid || item->pid != target->pid)
            continue;
        if (!eligible(*item))
            return ERROR_BUSY;
        ++count;
    }
    wchar_t message[512];
    swprintf_s(message, L"Set up %u matching USB Bluetooth dongle(s) (%04X:%04X) for Recorder?\n\n"
        L"Windows Bluetooth will stop using this model. Devices paired through it may disconnect. "
        L"Continue only if these dongles are dedicated to Recorder.", count, target->vid, target->pid);
    if (MessageBoxW(nullptr, message, L"Synchroni libusbK setup", MB_YESNO | MB_DEFBUTTON2 | MB_ICONWARNING) != IDYES)
        return ERROR_CANCELLED;

    // Extract only in a new, administrator-owned directory under Program Files.
    wchar_t programFiles[MAX_PATH];
    GUID id;
    wchar_t unique[40];
    if (FAILED(SHGetFolderPathW(nullptr, CSIDL_PROGRAM_FILES, nullptr, 0, programFiles)) ||
        FAILED(CoCreateGuid(&id)) || !StringFromGUID2(id, unique, 40))
        return ERROR_PATH_NOT_FOUND;
    const fs::path work = fs::path(programFiles) / "Synchroni" / "Drivers" / unique;
    if (!CreateDirectoryW(work.c_str(), nullptr))
        return GetLastError();

    const auto dir = work.u8string();
    const char *inf = "synchroni_libusbk.inf";
    wdi_options_prepare_driver prepare{};
    prepare.driver_type = WDI_LIBUSBK;
    char description[] = "Synchroni EEG Bluetooth Dongle";
    target->desc = description;
    int result = wdi_prepare_driver(target, dir.c_str(), inf, &prepare);
    if (result == WDI_SUCCESS)
        result = wdi_install_driver(target, dir.c_str(), inf, nullptr);
    std::error_code ignored;
    fs::remove_all(work, ignored);
    return result == WDI_SUCCESS ? 0 : ERROR_INSTALL_FAILURE;
}
