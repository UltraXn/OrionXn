@echo off
setlocal EnableDelayedExpansion

REM ==============================================================================
REM OrionXn Mutation Testing Runner (via WSL kali-linux)
REM Mutmut requiere entorno POSIX (fork/resource limits) no disponible en Windows nativo.
REM ==============================================================================

set "ORION_WSL_DIR=/mnt/c/Users/nacho/Desktop/Abyssal Throughts/orionXn/orionXn"

if "%~1"=="" (
    echo [MUTATION] Ejecutando analisis de mutacion incremental con mutmut...
    wsl -d kali-linux -e bash -c "cd '%ORION_WSL_DIR%' && UV_PROJECT_ENVIRONMENT=/tmp/orion_wsl_venv uv run mutmut run --max-children 4"
) else if "%~1"=="--results" (
    wsl -d kali-linux -e bash -c "cd '%ORION_WSL_DIR%' && UV_PROJECT_ENVIRONMENT=/tmp/orion_wsl_venv uv run mutmut results"
) else if "%~1"=="--show" (
    wsl -d kali-linux -e bash -c "cd '%ORION_WSL_DIR%' && UV_PROJECT_ENVIRONMENT=/tmp/orion_wsl_venv uv run mutmut show %2"
) else (
    wsl -d kali-linux -e bash -c "cd '%ORION_WSL_DIR%' && UV_PROJECT_ENVIRONMENT=/tmp/orion_wsl_venv uv run mutmut %*"
)

endlocal
