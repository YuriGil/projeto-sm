#!/usr/bin/env bash
# Guarda a chave do YouTube no servidor, sem mostrar na tela.
set -euo pipefail
destino=~/sm-dados/youtube.key
echo
echo "Cole a chave do YouTube e aperte Enter."
echo "(No Windows, clique com o botao direito para colar. Ela nao aparece na tela.)"
read -rs chave
chave=$(printf '%s' "$chave" | tr -d '[:space:]')
echo
if ! [[ "$chave" =~ ^[A-Za-z0-9_-]{30,80}$ ]]; then
  echo "Isso nao parece uma chave. Nada foi guardado. Abra de novo e tente outra vez."
  exit 1
fi
# A chave entra pelo stdin, para nao aparecer na lista de programas.
codigo=$(printf 'X-Goog-Api-Key: %s\n' "$chave" | curl -s -m 20 -o /dev/null -w '%{http_code}' -H @- \
  'https://www.googleapis.com/youtube/v3/videos?part=id&chart=mostPopular&regionCode=BR&maxResults=1' || true)
if [ "$codigo" != 200 ]; then
  echo "O YouTube nao aceitou a chave (codigo $codigo). Nada foi guardado."
  echo "Confira se a YouTube Data API v3 esta ATIVADA. Se acabou de ativar, espere 5 minutos."
  exit 1
fi
umask 077
printf '%s\n' "$chave" > "$destino"
chmod 600 "$destino"
systemctl --user restart sm
echo "PRONTO. Abra o Projeto SM e veja a aba Em alta. A primeira lista chega em cerca de 1 minuto."
