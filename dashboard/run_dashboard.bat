@echo off
rem Start the FailFix dashboard: sync results from the demo repository, then open Streamlit.
cd /d "%~dp0.."
if not exist ".venv\Scripts\activate.bat" (
    echo .venv was not found. Create it first, as shown under Setup in README.md.
    pause
    exit /b 1
)
call ".venv\Scripts\activate.bat"
python -m failfix.history sync --repo munngit/failfix-flaky-demo
if errorlevel 1 echo Could not sync with GitHub. Showing the results that are already saved.
cd dashboard
python -m streamlit run app.py
if errorlevel 1 pause
