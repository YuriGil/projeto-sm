#!/bin/bash
# Desliga ou religa os programas antigos do Docker. Nao apaga nada: nem programas, nem dados.
# Uso: sistema_antigo.sh desligar | religar
set -uo pipefail
acao=${1:-}; lista="$HOME/.sistema_antigo_lista"
conhecidos='n8n|postgres|ollama|vision|worker|^sm3-'
echo "O servidor vai pedir a sua senha. Ela nao aparece enquanto voce digita: e normal."
sudo -v || { echo "Senha nao aceita. Nada mudou."; exit 1; }

if [ "$acao" = desligar ]; then
  todos=$(sudo docker ps --format '{{.Names}}') || { echo "Nao consegui falar com o Docker. Nada mudou."; exit 1; }
  nomes=$(grep -Ei "$conhecidos" <<< "$todos" || true)
  outros=$(grep -Eiv "$conhecidos" <<< "$todos" | grep . || true)
  [ -n "$nomes" ] || { echo "O sistema antigo ja esta desligado."; exit 0; }
  echo; echo "Vou desligar:"; sed 's/^/  - /' <<< "$nomes"
  [ -z "$outros" ] || { echo "Nao conheco estes e nao vou mexer:"; sed 's/^/  - /' <<< "$outros"; }
  echo; read -rp "Digite S e aperte Enter para desligar (qualquer outra coisa cancela): " r
  [[ "$r" = [sS] ]] || { echo "Cancelado. Nada mudou."; exit 0; }
  # Guarda como cada um estava, para religar igual. Nao sobrescreve o que ja foi guardado.
  touch "$lista"
  for n in $nomes; do
    grep -q "^$n " "$lista" || echo "$n $(sudo docker inspect -f '{{.HostConfig.RestartPolicy.Name}}' "$n")" >> "$lista"
  done
  falhou=0
  # O banco de dados para por ultimo, depois de quem usa ele.
  for n in $(grep -vi postgres <<< "$nomes") $(grep -i postgres <<< "$nomes"); do
    echo "Desligando $n..."
    sudo docker update --restart=no "$n" > /dev/null && sudo docker stop -t 60 "$n" > /dev/null || { echo "  nao consegui desligar $n"; falhou=1; }
  done
  echo; free -h | awk 'NR==2 {print "Memoria livre agora: " $7}'
  [ $falhou = 0 ] && echo "PRONTO. O sistema antigo esta desligado, mesmo se o servidor reiniciar. Nada foi apagado." || echo "Alguma parte falhou. Copie esta tela e envie ao Claude."
elif [ "$acao" = religar ]; then
  [ -s "$lista" ] || { echo "Nao ha nada guardado para religar."; exit 0; }
  falhou=0
  while read -r n regra <&3; do
    echo "Religando $n..."
    sudo docker update --restart="${regra:-no}" "$n" > /dev/null && sudo docker start "$n" > /dev/null || { echo "  nao consegui religar $n"; falhou=1; }
  done 3< <(grep -i postgres "$lista"; grep -vi postgres "$lista")
  [ $falhou = 0 ] && { rm -f "$lista"; echo "PRONTO. O sistema antigo esta ligado de novo."; } || echo "Alguma parte falhou. Copie esta tela e envie ao Claude."
else
  echo "Use: desligar ou religar"; exit 1
fi
