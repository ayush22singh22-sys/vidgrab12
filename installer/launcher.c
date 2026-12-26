/* VidGrab.exe - runs app\app.py with the Python in runtime\, inside this process,
 * so Windows shows VidGrab (not Python) in the taskbar and the task manager. */
#include <windows.h>
#include <shlwapi.h>

typedef int (*py_main_t)(int, wchar_t **);

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE previous, PWSTR line, int show)
{
    wchar_t self[1024], home[1024], dll[1024], script[1024];
    if (!GetModuleFileNameW(NULL, self, 1024)) return 1;
    lstrcpynW(home, self, 1024);
    PathRemoveFileSpecW(home);
    PathCombineW(script, home, L"app\\app.py");
    PathAppendW(home, L"runtime");
    PathCombineW(dll, home, L"python313.dll");

    /* Settings of another Python on this computer must not leak in */
    SetEnvironmentVariableW(L"PYTHONHOME", home);
    SetEnvironmentVariableW(L"PYTHONPATH", NULL);
    SetEnvironmentVariableW(L"PYTHONNOUSERSITE", L"1");
    SetEnvironmentVariableW(L"VIDGRAB_SETUP_DONE", L"1");

    HMODULE python = LoadLibraryExW(dll, NULL, LOAD_WITH_ALTERED_SEARCH_PATH);
    py_main_t run = python ? (py_main_t)(void *)GetProcAddress(python, "Py_Main") : NULL;
    if (!run) {
        MessageBoxW(NULL, L"VidGrab is incomplete. Please install it again.", L"VidGrab", MB_ICONERROR);
        return 1;
    }
    int argc = 0;
    wchar_t **given = CommandLineToArgvW(GetCommandLineW(), &argc);
    wchar_t *argv[16] = { self, script };
    int n = 2;
    for (int i = 1; given && i < argc && n < 15; i++) argv[n++] = given[i];
    return run(n, argv);
}
