@echo off
title EV Creator Studio - huan luyen giong rieng
REM EV Creator Studio - cai bo HUAN LUYEN GIONG RIENG (LoRA VieNeu-TTS) roi chay. Bam dup file nay.
REM Can card NVIDIA khoang 6 GB VRAM. Lan dau mat 10-30 phut va can Internet (PyTorch CUDA ~2-3 GB).
REM Sau khi chay: mo menu "Giong rieng" trong ung dung de thu giong va huan luyen.
cd /d "%~dp0"
where py >nul 2>nul && (py -3 run.py --with-voice-train %*) || (python run.py --with-voice-train %*)
pause
