@echo off
setlocal
cd /d "%~dp0"
if not defined JAVA_HOME (
  if exist "C:\Program Files\Eclipse Adoptium\jdk-17.0.21.9-hotspot" set "JAVA_HOME=C:\Program Files\Eclipse Adoptium\jdk-17.0.21.9-hotspot"
)
call gradlew.bat assembleDebug %*
if errorlevel 1 (
  echo.
  echo Build failed. Check that JDK 17 and Android SDK 35 are installed.
  pause
  exit /b 1
)
echo.
echo APK: app\build\outputs\apk\debug\app-debug.apk
echo Install with: adb install -r app\build\outputs\apk\debug\app-debug.apk
pause
