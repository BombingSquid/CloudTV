/* Native x64 entry point for the embeddable CPython distribution. */
#define WIN32_LEAN_AND_MEAN
#define _WIN32_WINNT 0x0A00
#include <windows.h>
#include <wchar.h>

typedef int (__cdecl *PythonMain)(int, wchar_t **);

static int start_cloudtv(void) {
    static wchar_t exe[32768], internal[32768], library[32768];
    DWORD count = GetModuleFileNameW(NULL, exe, ARRAYSIZE(exe));
    if (!count || count >= ARRAYSIZE(exe) - 32) return -1;
    wcscpy(internal, exe);
    wchar_t *leaf = wcsrchr(internal, L'\\');
    if (!leaf) return -1;
    wcscpy(leaf + 1, L"_internal");
    wcscpy(library, internal);
    wcscat(library, L"\\python312.dll");

    if (!SetDefaultDllDirectories(LOAD_LIBRARY_SEARCH_SYSTEM32 | LOAD_LIBRARY_SEARCH_USER_DIRS) ||
        !AddDllDirectory(internal)) return -1;
    HMODULE python = LoadLibraryExW(library, NULL,
        LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32 | LOAD_LIBRARY_SEARCH_USER_DIRS);
    if (!python) return -1;
    PythonMain main_python = (PythonMain)GetProcAddress(python, "Py_Main");
    if (!main_python) return -1;
    /* Do not forward arbitrary command-line switches to the interpreter. */
    wchar_t *args[] = {exe, L"-I", L"-B", L"-m", L"cloudtv_bootstrap", NULL};
    return main_python(5, args);
}

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE previous, LPWSTR arguments, int show) {
    int result = start_cloudtv();
    if (result < 0) {
        MessageBoxW(NULL, L"CloudTV 无法加载本地运行库。请检查安装是否完整。",
                    L"CloudTV", MB_ICONERROR | MB_OK);
        return 1;
    }
    return result;
}
