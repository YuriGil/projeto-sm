#!/usr/bin/env bash
# Liga o celular ao Projeto SM pela rede privada do Tailscale.
# Nao abre porta no roteador e nao publica nada na internet aberta.
set -euo pipefail

echo
echo "=== 1 de 4: instalar o Tailscale (pode pedir a senha do servidor) ==="
if ! command -v tailscale >/dev/null; then
  pasta=$(mktemp -d)
  curl -fsSL https://tailscale.com/install.sh -o "$pasta/instalar.sh"
  sh "$pasta/instalar.sh"
  rm -r "$pasta"
else
  echo "Ja estava instalado."
fi

echo
echo "=== 2 de 4: entrar na sua conta ==="
echo "Se aparecer um link https://login.tailscale.com/..., abra no navegador e entre."
sudo tailscale up --accept-dns=false

echo
echo "=== 3 de 4: ligar o Projeto SM na rede privada ==="
echo "Se aparecer um link pedindo para ativar HTTPS, abra e confirme."
sudo tailscale serve --bg 8200

echo
echo "=== 4 de 4: conferir ==="
nome=$(tailscale status --json | python3 -c 'import json,sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))')
printf '%s\n' "$nome" > ~/sm-dados/endereco.txt
for _ in $(seq 12); do
  if curl -fsS --max-time 10 --resolve "$nome:443:$(tailscale ip -4)" "https://$nome/" -o /dev/null 2>/dev/null; then
    echo
    echo "PRONTO. No celular, com o Tailscale ligado, abra no Chrome:"
    echo
    echo "    https://$nome"
    echo
    exit 0
  fi
  sleep 5
done
echo "Quase: o endereco e https://$nome mas ainda nao respondeu."
echo "Copie o que apareceu nesta janela e envie ao Claude (nao envie senhas)."
exit 1
