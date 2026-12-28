#!/usr/bin/env bash
# Guarda a chave (token) do Instagram no servidor, sem mostrar na tela.
set -euo pipefail
destino=~/sm-dados/instagram.key
echo
echo "Cole a chave do Instagram e aperte Enter."
echo "(No Windows, clique com o botao direito para colar. Ela nao aparece na tela.)"
read -rs chave
chave=$(printf '%s' "$chave" | tr -d '[:space:]')
echo
if ! [[ "$chave" =~ ^[A-Za-z0-9_-]{60,900}$ ]]; then
  echo "Isso nao parece uma chave. Nada foi guardado. Abra de novo e tente outra vez."
  exit 1
fi
# So pergunta de quem e a conta. A chave entra pelo stdin, para nao aparecer na lista de programas.
resposta=$(printf 'url = "https://graph.instagram.com/me?fields=user_id,username,account_type&access_token=%s"\n' "$chave" \
  | curl -s -m 20 -K - || true)
conta=$(printf '%s' "$resposta" | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
    print(d["username"], "-", d.get("account_type", "?"))
except Exception:
    pass')
if [ -z "$conta" ]; then   # apps novos da Meta: chave do "Unified login"
  resposta=$(printf 'url = "https://graph.facebook.com/v27.0/me/assigned_instagram_accounts?fields=id,username&access_token=%s"\n' "$chave" \
    | curl -s -m 20 -K - || true)
  conta=$(printf '%s' "$resposta" | python3 -c '
import json, sys
try:
    print(", ".join("@" + x["username"] for x in json.load(sys.stdin)["data"]))
except Exception:
    pass')
fi
if [ -z "$conta" ]; then
  echo "O Instagram nao aceitou a chave. Nada foi guardado."
  echo "Gere outra no painel da Meta (botao Generate token) e tente de novo."
  exit 1
fi
umask 077
printf '%s\n' "$chave" > "$destino"
chmod 600 "$destino"
echo "PRONTO. Conta ligada: $conta"
echo "Nada foi publicado."
