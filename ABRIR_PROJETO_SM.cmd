@echo off
title Projeto SM - deixe esta janela aberta
echo Abrindo o Projeto SM...
echo O servidor fica sempre ligado. Esta janela e so o caminho entre o PC e ele.
echo Se a conexao cair, ela volta sozinha. Para sair, feche esta janela.
curl -s -o nul -m 3 http://127.0.0.1:8200/ && (start "" http://127.0.0.1:8200 & exit /b)
start "" /b cmd /c "timeout /t 5 /nobreak >nul & start http://127.0.0.1:8200"
:ligar
ssh -N -o BatchMode=yes -o ConnectTimeout=10 -o ServerAliveInterval=15 -o ServerAliveCountMax=3 -o ExitOnForwardFailure=yes -L 127.0.0.1:8200:127.0.0.1:8200 sm3
echo.
echo %time:~0,5%  Sem conexao com o servidor. Tento de novo em 5 segundos.
echo Se demorar, veja se o servidor esta ligado e com o cabo de rede bem encaixado.
timeout /t 5 /nobreak >nul
goto ligar
