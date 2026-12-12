@echo off
chcp 65001 >nul
title DerivGen Workstation 启动器
rem ============================================================
rem  DerivGen 开发模式一键启动（双击运行）
rem  窗口1 = 前端服务(vite:1420)  窗口2 = 软件本体(已编译dev壳)
rem  引擎(Python)由软件自动拉起，无需手动启动。
rem  渲染修复参数(--disable-gpu/--no-sandbox)与单实例护栏已固化进 exe，
rem  任何启动方式都生效；重复双击不会产生第二个实例抢浏览器 profile。
rem  关闭软件：直接关窗口2；窗口1可一并关闭。
rem ============================================================
set "UI=%~dp0derivgen_ui"

start "DerivGen 前端服务(勿关)" cmd /k chcp 65001 ^>nul ^& cd /d "%UI%" ^& npm run dev

echo 等待前端服务就绪(端口1420)...
set /a n=0
:wait
ping -n 2 127.0.0.1 >nul
netstat -ano | findstr ":1420 " | findstr "LISTENING" >nul
if not errorlevel 1 goto launch
set /a n+=1
if %n% lss 30 goto wait
echo [警告] 30秒内未检测到前端服务，仍尝试启动软件；若白屏请查看窗口1报错。
:launch
start "" "%UI%\src-tauri\target\debug\tauri-app.exe"
echo 软件已启动。本窗口可关闭。
ping -n 6 127.0.0.1 >nul
