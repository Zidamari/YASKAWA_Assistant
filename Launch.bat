@echo off
setlocal enabledelayedexpansion

REM Force window to stay open even if script crashes
if not "%1"=="MAX" start /MAX cmd /k %0 MAX & exit /b

title Yaskawa Assistant Loader
REM Changed color to 0B (Light Aqua/Blue) to match Yaskawa branding
color 0B

echo.
echo #####   ####### #######    ###########  #####  ######   #######  #####   ######  ######   ######    
echo  #####  ###### #########   ###########  ##### ######   #########  #####  ######  ######  ########   
echo   ###########  ##########  #####        ###########    #########  ##### ######## #####  ##########  
echo    #########  ###########  #########    #########     ##### #####  ################### ###########  
echo     ######   ###### ######   #########  ##########   ###### #####  ##################  #####  ##### 
echo     ######   #############       ###### ############ #############  ################# ############# 
echo     ######  ########################### ##### #####################  ###### ######## ###############
echo     ######  #####     ################  #####  ##########     #####  ######  ######  ######    #####
echo.
echo ============================================
echo    YASKAWA RAG + LLM ASSISTANT
echo ============================================
echo.
echo Current directory: %CD%
echo.
timeout /t 2 /nobreak >nul

REM Detect and activate virtual environment
set VENV_FOUND=0

if exist ".venv\Scripts\activate.bat" (
    echo [INFO] Found .venv virtual environment
    set VENV_FOUND=1
    echo [INFO] Activating .venv...
    call .venv\Scripts\activate.bat
    if !errorlevel! neq 0 (
        echo [ERROR] Failed to activate .venv
        goto :error
    )
    echo [SUCCESS] .venv activated
) else if exist "venv\Scripts\activate.bat" (
    echo [INFO] Found venv virtual environment
    set VENV_FOUND=1
    echo [INFO] Activating venv...
    call venv\Scripts\activate.bat
    if !errorlevel! neq 0 (
        echo [ERROR] Failed to activate venv
        goto :error
    )
    echo [SUCCESS] venv activated
) else if exist "env\Scripts\activate.bat" (
    echo [INFO] Found env virtual environment
    set VENV_FOUND=1
    echo [INFO] Activating env...
    call env\Scripts\activate.bat
    if !errorlevel! neq 0 (
        echo [ERROR] Failed to activate env
        goto :error
    )
    echo [SUCCESS] env activated
) else (
    echo [WARNING] No virtual environment found in:
    echo   - .venv\Scripts\activate.bat
    echo   - venv\Scripts\activate.bat
    echo   - env\Scripts\activate.bat
    echo.
    echo [INFO] Using global Python environment...
)
echo.
timeout /t 1 /nobreak >nul

echo [STEP 1/4] Checking Python installation...
python --version 2>nul
if %errorlevel% neq 0 (
    echo [ERROR] Python not found in PATH!
    echo.
    echo Please either:
    echo 1. Install Python from python.org
    echo 2. Make sure your virtual environment is set up correctly
    goto :error
)
echo [SUCCESS] Python found
echo.
timeout /t 1 /nobreak >nul

echo [STEP 2/4] Checking required packages...
python -c "import flask" 2>nul
if %errorlevel% neq 0 (
    echo [ERROR] flask not installed
    goto :install_packages
)
python -c "import flask_cors" 2>nul
if %errorlevel% neq 0 (
    echo [ERROR] flask_cors not installed
    goto :install_packages
)
python -c "import ollama" 2>nul
if %errorlevel% neq 0 (
    echo [ERROR] ollama not installed
    goto :install_packages
)
python -c "import chromadb" 2>nul
if %errorlevel% neq 0 (
    echo [ERROR] chromadb not installed
    goto :install_packages
)
python -c "import webview" 2>nul
if %errorlevel% neq 0 (
    echo [ERROR] pywebview not installed
    goto :install_packages
)
echo [SUCCESS] All packages installed
goto :packages_ok

:install_packages
echo.
echo [INFO] Installing missing packages...
echo.
pip install flask flask-cors ollama chromadb pywebview
if %errorlevel% neq 0 (
    echo [ERROR] Package installation failed!
    echo.
    echo Please install manually:
    echo   pip install flask flask-cors ollama chromadb pywebview
    goto :error
)
echo [SUCCESS] Packages installed
echo.
:packages_ok
timeout /t 1 /nobreak >nul

echo [STEP 3/4] Checking for database...
if exist "chroma_db" (
    echo [SUCCESS] Database found
) else (
    echo [WARNING] Database not found!
    echo [INFO] You need to run ingest.py first to build the database
    echo.
    choice /C YN /M "Do you want to continue anyway"
    if !errorlevel! equ 2 goto :error
)
echo.
timeout /t 1 /nobreak >nul

echo [STEP 4/4] Starting Yaskawa Assistant...
echo.
echo ============================================
echo.
python server.py
set EXIT_CODE=%errorlevel%
echo.
echo ============================================

if %EXIT_CODE% neq 0 (
    echo [ERROR] Application crashed with exit code %EXIT_CODE%
    echo.
    echo Common issues:
    echo 1. Database not found - Run ingest.py first
    echo 2. Ollama not running - Start Ollama service  
    echo 3. Port 5000 already in use - Close other apps
    echo 4. Missing dependencies - Check error above
    goto :error
) else (
    echo [INFO] Application closed normally
    echo.
    timeout /t 3 /nobreak >nul
    exit /b 0
)

:error
echo.
echo ============================================
echo [FAILED] Press any key to exit...
echo ============================================
pause >nul
exit /b 1