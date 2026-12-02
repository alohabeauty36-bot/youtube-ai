@echo off
title EV Creator Studio - dao dien AI
REM EV Creator Studio - cai giong doc that (VieNeu-TTS) + phan AI cua bo Dao dien dung phim
REM (OpenCLIP cham hinh khop nghia, stable-ts phu de khop tung tu) roi chay. Bam dup file nay.
REM Lan dau mat 5-15 phut va can Internet (tai khoang 1-2 GB thu vien + model).
cd /d "%~dp0"
where py >/dev/null 2>/dev/null && (py -3 run.py --with-tts --with-director-ai %*) || (python run.py --with-tts --with-director-ai %*)
pause
