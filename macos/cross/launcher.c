// Use only the runtime and modules embedded in this copy of CloudTV.app.
#include <Python.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <stdlib.h>
#include <string.h>

int main(void) {
    char executable[PATH_MAX], home[PATH_MAX];
    uint32_t length = sizeof executable;
    if (_NSGetExecutablePath(executable, &length) || !realpath(executable, home))
        return 1;
    char *name = strrchr(home, '/');
    if (!name || (size_t)(name - home) + sizeof("/../Resources") > sizeof home)
        return 1;
    strcpy(name, "/../Resources");
    if (!realpath(home, executable))
        return 1;
    PyConfig config;
    PyConfig_InitIsolatedConfig(&config);
    config.write_bytecode = 0;
    config.site_import = 0;
    PyStatus status = PyConfig_SetBytesString(&config, &config.home, executable);
    if (!PyStatus_Exception(status))
        status = PyConfig_SetString(&config, &config.run_command,
            L"import sys, runpy\n"
            L"sys.frozen = True\n"
            L"sys._MEIPASS = sys.prefix\n"
            L"sys.path.insert(0, sys.prefix + '/packages')\n"
            L"runpy.run_module('cloudtv', run_name='__main__', alter_sys=True)\n");
    if (!PyStatus_Exception(status))
        status = Py_InitializeFromConfig(&config);
    PyConfig_Clear(&config);
    if (PyStatus_Exception(status))
        Py_ExitStatusException(status);
    return Py_RunMain();
}
