# Projeto SM: guia para quem vai ajudar no código

Assistente de social media que roda num servidor caseiro. A pessoa envia fotos e vídeos brutos; o app separa os
melhores trechos, monta Reels e carrosséis, aprende o gosto por cliques, organiza a agenda e, só depois de
aprovação humana, publica Reels pela API oficial do Instagram. Primeiro nicho: tatuagem; também há música e gastronomia.

O dono do projeto não programa. O código foi escrito com o Claude Code, então desconfie do que ler e questione à vontade.

## Rodar no seu computador

Desenvolvido e testado em Ubuntu com Python 3.14, numpy 2.3, Pillow 12.1 e ffmpeg 8. No Windows, use WSL (não testado).

```bash
sudo apt install ffmpeg python3-numpy python3-pil
mkdir -p ~/sm-teste/dados ~/sm-teste/entrada
SM_DADOS=~/sm-teste/dados SM_ENTRADA=~/sm-teste/entrada SM_DRIVE_MARCA= python3 -B app/app.py
```

Abra <http://127.0.0.1:8200>. O app começa vazio: envie fotos ou vídeos seus pela tela.
O pacote não traz banco, fotos, vídeos nem chaves de conta.

Testes (pastas temporárias, não tocam em dados reais):

```bash
cd app && python3 -B -m unittest teste_app             # 97 testes, alguns minutos em sequência
cd triagem && python3 -B -m unittest teste_triagem     # 13 testes
```

## Arquitetura

- Um processo Python: `http.server` da biblioteca padrão, SQLite e `ffmpeg` por `subprocess`. Sem framework e sem etapa de build.
- Threads de fundo: um trabalhador (triagem e montagem) e dois vigias (tendências e Instagram).
- `tela.html`, `*.js` e `visual/` são lidos do disco a cada pedido; mudança em `.py` exige reiniciar.
- Escuta só em `127.0.0.1` e recusa `Host` desconhecido. O celular entra pelo Tailscale Serve.

| Onde | O que faz |
|---|---|
| `app/app.py` | Servidor, rotas, banco e trabalhador de fundo |
| `app/tela.html`, `editor.js`, `midia.js`, `redes.js`, `carregando.js` (avisos de carregamento), `visual/` | Interface em JavaScript puro |
| `triagem/` | Acha trechos bons e ruins nos vídeos, sem IA; `placa.py` usa a placa de vídeo (VAAPI) |
| `montagem.py`, `formatos.py`, `edicao.py`, `estudio.py`, `efeitos.py`, `fotos.py` | Receita e montagem dos Reels |
| `artes.py`, `marca.py` | Carrosséis e identidade visual |
| `gosto.py`, `aprendizado.py`, `metricas.py`, `piloto.py` | Aprendizado do gosto e sugestões |
| `instagram.py`, `tiktok.py`, `tendencias.py` | APIs oficiais (Meta, TikTok, YouTube) |
| `som.py`, `trilha.py`, `visao.py` | Áudio, música e visão local; whisper.cpp e o modelo de visão são instalados à parte |
| `perfil_<nicho>.json` | Conteúdo de cada nicho |
| `celular/` | Scripts de instalação no servidor e serviço do systemd |

`DIARIO_CONTINUIDADE.md` (entregue à parte, fora do Git) tem o histórico de decisões e problemas. As partes mais antigas falam do sistema anterior (n8n e Docker), que foi abandonado.

## Regras do projeto

1. Nada é publicado sem aprovação humana.
2. Só APIs oficiais. Sem raspagem de dados e sem burlar plataformas.
3. Sem IA paga ou externa: tudo roda no servidor de casa (só processador, com placa de vídeo fraca).
4. Material sem consentimento da pessoa fotografada não é analisado nem mostrado (`SM_PAUSADOS` no código).
5. Leve, simples e com pouco consumo de energia.
6. Chaves e dados de clientes nunca entram no repositório.

## Limites conhecidos, bons pontos para começar

- **Não há login.** Quem alcança a porta pode tudo, inclusive publicar e apagar. A proteção hoje é só a rede.
- `app.py`, `tela.html` e `teste_app.py` estão grandes (cerca de 100 a 160 KB cada).
- O Git começou em 28/12/2026; antes disso as versões eram cópias de pasta, sem histórico.
- O app publica Reels, mas ainda não publica carrosséis. No TikTok, só envia rascunho.
- Fotos HEIC (iPhone) ainda não são aceitas, e o disco do servidor não é criptografado.

## Onde sua opinião ajuda mais

1. Segurança: como colocar login e um modo "somente ver" sem complicar.
2. Se a arquitetura aguenta mais nichos e mais usuários, e o que separar primeiro.
3. Qualidade dos Reels montados e desempenho do `ffmpeg`.
4. O que está complicado demais e pode ser apagado.
