// Instagram e TikTok: numeros de quem a pessoa admira, musicas, comentarios e ligacao do TikTok.
// Usa el, enviar, avisar, dados e desenhar, que ficam em tela.html.
const numeroBr = v => v == null ? 'ainda sem número' : v.toLocaleString('pt-BR');
const linkFora = (href, texto) => el('a', {href, target: '_blank', rel: 'noopener noreferrer', textContent: texto});
const vezesDoNormal = v => v.toLocaleString('pt-BR', {maximumFractionDigits: v < 10 ? 1 : 0}) + ' vezes o normal deste perfil';

// ---------- o que aprendi com as redes ----------
const vezesBr = v => v.toLocaleString('pt-BR', {maximumFractionDigits: 2});
function aprendiComAsRedes() {
  const l = dados.instagram?.licoes;
  if (!l || !dados.instagram.ligado || !l.reels) return [];
  const claras = l.itens.filter(x => x.claro), iguais = l.itens.filter(x => !x.claro);
  return [el('h2', {textContent: 'O que aprendi com as redes'}),
    el('p', {}, 'Li ' + l.reels + ' Reels de ' + l.perfis + ' perfis que você admira' + (l.medidos ? ' e medi duração, cortes e movimento de ' + l.medidos + ' deles' : '') + '. Leio de novo todo dia.'),
    ...(claras.length ? [el('h3', {textContent: 'Fez diferença'}), el('div', {className: 'etapas'}, ...claras.map(x => el('div', {className: 'cartao'}, el('h3', {textContent: x.assunto}),
      el('ul', {}, ...x.grupos.map((g, i) => el('li', {}, el(i ? 'span' : 'strong', {textContent: g.nome + ': ' + vezesBr(g.vezes) + ' × o normal do perfil'}), el('span', {className: 'fraco', textContent: ' · ' + g.n + ' Reels'})))))))] : []),
    ...(iguais.length ? [el('p', {textContent: 'Não fez diferença até agora: ' + iguais.map(x => x.assunto.toLowerCase()).join(', ') + '.'})] : []),
    el('p', {textContent: 'O que faço com isso: miro os Reels em ' + Math.round(l.alvo) + ' segundos' + (l.medidos >= 12 ? ', a duração comum entre eles' : ' até conseguir medir') + (perguntaRende() ? ', e ofereço perguntas prontas para a legenda na hora de publicar.' : '.')}),
    el('p', {className: 'fraco', textContent: 'Guardo só números, nunca o vídeo dos outros. Só dá para medir os Reels de quem deixa o download ligado. E andar junto não é prova: com mais Reels, isto pode mudar.'})];
}
const perguntaRende = () => dados.instagram?.licoes?.itens.some(x => x.claro && x.assunto === 'Pergunta na legenda' && x.grupos[0].nome === 'com pergunta');
function perguntaNaLegenda(p, g) {
  const nicho = dados.trabalhos?.find(t => t.pasta === g.projeto)?.nicho, l = dados.nichos?.[nicho]?.perguntas || [];
  if (!perguntaRende() || !l.length || p.legenda.includes('?')) return [];
  return [el('p', {className: 'fraco', textContent: 'Nos perfis que você admira, legenda com pergunta tem rendido mais. Toque para juntar uma:'}),
    el('div', {className: 'linha ideias'}, ...l.map(t => el('button', {type: 'button', textContent: t, onclick: () => {p.legenda = (p.legenda.trim() + '\n\n' + t).trim(); desenhar()}})))];
}

// ---------- quem voce admira ----------
let maisAdmirados = false;
function admirados() {
  const a = dados.instagram?.admirados;
  if (!a || !dados.instagram.ligado) return [];
  const lista = maisAdmirados ? a.itens : a.itens.slice(0, 9);
  return [el('h2', {textContent: 'O que está funcionando para quem você admira'}),
    el('p', {className: 'fraco', textContent: 'Reels do Instagram dos perfis da sua lista em Meu gosto, dos últimos 6 meses. Primeiro os que passaram mais longe do normal do próprio perfil: assim um perfil gigante não ganha só por ser gigante. Os seus Reels partem daqui.'}),
    ...(a.erro ? [el('p', {textContent: a.erro})] : []),
    lista.length ? el('div', {className: 'etapas'}, ...lista.map(v => el('div', {className: 'cartao'},
      el('h3', {textContent: '@' + v.perfil}), el('p', {textContent: v.titulo}),
      el('p', {className: 'fraco', textContent: numeroBr(v.vistas) + ' visualizações · ' + vezesDoNormal(v.vezes) + ' · ' + new Date(v.publicado).toLocaleDateString('pt-BR')}),
      linkFora(v.link, 'Ver no Instagram')))) : el('p', {className: 'fraco', textContent: a.quando ? 'Nenhum destaque agora.' : 'Buscando os números agora…'}),
    ...(a.itens.length > 9 ? [el('p', {}, el('button', {textContent: maisAdmirados ? 'Mostrar menos' : 'Mostrar todos (' + a.itens.length + ')', onclick: () => {maisAdmirados = !maisAdmirados; desenhar()}}))] : []),
    ...(a.fora.length ? [el('p', {className: 'fraco', textContent: 'Sem números, porque a conta não é profissional ou mudou de nome: ' + a.fora.map(x => '@' + x).join(', ')})] : [])];
}

// ---------- musicas ----------
const duracaoBr = s => s == null ? '' : Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0');
const nomeDaMusica = m => m.titulo + (m.autor ? ' · ' + m.autor : '');
function musicasEmAlta() {
  const m = dados.instagram?.musicas;
  if (!m || !dados.instagram.ligado) return [];
  const bloco = (titulo, tipo) => {
    const l = m.filter(x => x.tipo === tipo);
    return l.length ? [el('h3', {textContent: titulo}), el('ul', {}, ...l.map(x => el('li', {}, linkFora(x.link, nomeDaMusica(x)), ' ', el('span', {className: 'fraco', textContent: duracaoBr(x.duracao)}))))] : [];
  };
  return [el('h2', {textContent: 'Músicas em alta no Instagram'}), el('p', {className: 'fraco', textContent: 'Lista oficial do Instagram, só com o que ele libera para usar por aqui. Toque para ouvir lá. Você escolhe a música na hora de publicar o Reel.'}),
    ...(m.length ? [...bloco('Músicas', 'music'), ...bloco('Áudios originais', 'original_sound')] : [el('p', {className: 'fraco', textContent: 'Buscando a lista…'})])];
}
let achadas = null, buscaMusica = '';
function escolherMusica(p, g) {   // p = rascunho da publicacao (postando)
  if (g.vol_original || g.trilha) return [el('p', {className: 'fraco', textContent: 'Este Reel já tem som próprio. Se escolher uma música, os dois tocam juntos.'}), ...listaDeMusica(p, g)];
  return [...listaDeMusica(p, g)];
}
function listaDeMusica(p, g) {
  const lista = achadas ?? (dados.instagram.musicas || []).slice(0, 8);
  const campo = el('input', {placeholder: 'Nome da música ou do artista', value: buscaMusica, maxLength: 60});
  campo.setAttribute('aria-label', 'Buscar música'); campo.oninput = () => {buscaMusica = campo.value};
  const procurar = async () => {
    campo.blur();
    if (!buscaMusica.trim()) {achadas = null; return desenhar()}
    try {
      const r = await fetch('/api/musicas?' + new URLSearchParams({q: buscaMusica})), j = await r.json();
      if (!r.ok) throw Error(j.erro);
      achadas = j.musicas; if (!achadas.length) avisar('Não achei essa música liberada para usar por aqui.');
    } catch (e) {avisar('Não busquei: ' + e.message)}
    desenhar();
  };
  const volume = el('input', {type: 'range', min: 1, max: 100, value: p.vol_musica ?? 100});
  volume.oninput = () => {p.vol_musica = +volume.value};
  const ficha = (texto, ligado, f) => {const b = el('button', {textContent: texto, onclick: f}); b.setAttribute('aria-pressed', ligado); return b};
  return [el('strong', {textContent: 'Música do Instagram'}), el('div', {className: 'linha'}, campo, el('button', {textContent: 'Buscar', onclick: procurar})),
    el('div', {className: 'linha'}, ficha('Sem música', !p.musica, () => {p.musica = null; desenhar()}),
      ...(p.musica && !lista.some(m => m.id === p.musica.id) ? [p.musica, ...lista] : lista).map(m => ficha(nomeDaMusica(m), p.musica?.id === m.id, () => {p.musica = m; desenhar()}))),
    ...(p.musica && p.musica.id === g?.musica?.id ? [el('p', {className: 'fraco', textContent: 'É a música deste Reel: os cortes foram feitos para ela tocando do começo. Com outra, a batida não vai bater.'})] : []),
    ...(p.musica ? [el('p', {}, linkFora(p.musica.link, 'Ouvir "' + p.musica.titulo + '" no Instagram')), el('label', {className: 'regua'}, 'Volume da música', volume, '')] : [])];
}

// ---------- comentarios ----------
const respostas = {};
function comentarios() {
  const l = dados.instagram?.comentarios || [], conta = '@' + dados.instagram.conta.username;
  if (!l.length) return [el('h2', {textContent: 'Comentários'}), el('p', {className: 'fraco', textContent: 'Nenhum comentário esperando resposta. Quando alguém comentar, aparece aqui com sugestões de resposta.'})];
  return [el('h2', {textContent: 'Comentários para responder (' + l.length + ')'}), el('p', {className: 'fraco', textContent: 'Toque numa sugestão, mude como quiser e envie. Nada é respondido sozinho.'}),
    ...l.map(c => {
      const texto = el('textarea', {value: respostas[c.id] || '', rows: 2, maxLength: 1000, className: 'larga'});
      texto.setAttribute('aria-label', 'Resposta para ' + c.autor); texto.oninput = () => {respostas[c.id] = texto.value};
      return el('div', {className: 'cartao'}, el('strong', {textContent: '@' + c.autor}), el('p', {textContent: c.texto}),
        el('p', {className: 'fraco', textContent: new Date(c.quando).toLocaleDateString('pt-BR') + (c.post ? ' · no post: ' + c.post : '')}),
        ...(c.estado === 'incerto' ? [el('p', {textContent: 'Não sei se a última resposta saiu. Confira no Instagram antes de enviar de novo.'})] : []),
        el('div', {className: 'linha ideias'}, ...c.sugestoes.map(s => el('button', {textContent: s, onclick: () => {respostas[c.id] = texto.value = s}}))), el('p', {}), texto,
        el('div', {className: 'linha'}, el('button', {textContent: 'Responder como ' + conta, className: 'principal', onclick: async () => {
          if (!texto.value.trim()) return avisar('Escreva ou escolha uma resposta.');
          if (!confirm('Enviar esta resposta agora? Ela fica pública.\n\n' + texto.value)) return;
          if (await enviar('/api/responder', {id: c.id, texto: texto.value, conferi: c.estado === 'incerto'}, 'Respondido')) delete respostas[c.id];
        }}), el('button', {textContent: 'Não precisa responder', onclick: () => enviar('/api/responder', {id: c.id, ignorar: true}, 'Tirado da lista')})));
    })];
}

// ---------- tiktok ----------
let chavesTikTok = {client_key: '', client_secret: ''};
function tiktok() {
  const t = dados.tiktok;
  if (!t) return [];
  const topo = el('h2', {textContent: 'TikTok'}), erro = t.erro ? [el('p', {textContent: t.erro})] : [];
  const desligar = el('button', {textContent: 'Trocar as chaves', onclick: () => confirm('Desligar o TikTok daqui? Nada é apagado no TikTok.') && enviar('/api/tiktok', {desligar: true}, 'Desligado')});
  if (!t.chaves) {
    const campo = (k, nome) => {const i = el('input', {type: 'password', autocomplete: 'off', value: chavesTikTok[k]}); i.oninput = () => {chavesTikTok[k] = i.value}; return el('label', {className: 'campo'}, nome, i)};
    return [topo, el('p', {textContent: 'Ainda não está ligado. Crie o app no site de desenvolvedores do TikTok e cole as duas chaves aqui. Elas ficam só no seu servidor.'}),
      el('p', {}, 'Endereço de volta para cadastrar lá (Redirect URI): ', el('code', {textContent: t.volta})),
      el('div', {className: 'linha'}, el('button', {textContent: 'Copiar endereço', onclick: () => navigator.clipboard.writeText(t.volta).then(() => avisar('Copiado'), () => avisar('Segure o dedo no endereço para copiar'))}), linkFora('https://developers.tiktok.com/apps', 'Abrir o site do TikTok')),
      el('div', {className: 'cartao formulario'}, campo('client_key', 'Client key'), campo('client_secret', 'Client secret'),
        el('button', {textContent: 'Guardar chaves', className: 'principal', onclick: async () => {document.activeElement.blur(); if (await enviar('/api/tiktok', chavesTikTok, 'Chaves guardadas')) {chavesTikTok = {client_key: '', client_secret: ''}; desenhar()}}}))];
  }
  if (!t.ligado) return [topo, ...erro, el('p', {textContent: 'Chaves guardadas. Falta entrar com a sua conta.'}), el('div', {className: 'linha'}, el('a', {href: '/tiktok/entrar', textContent: 'Entrar com TikTok'}), desligar)];
  const c = t.conta;
  return [topo, ...erro, el('p', {textContent: c ? c.display_name + ' · ' + numeroBr(c.follower_count) + ' seguidores · ' + numeroBr(c.video_count) + ' vídeos' : 'Ligado. Buscando seus números…'}),
    el('div', {className: 'linha'}, el('button', {textContent: 'Buscar agora', onclick: () => enviar('/api/tiktok', {buscar: true}, 'Resultados atualizados')}), el('a', {href: '/tiktok/entrar', textContent: 'Entrar de novo'}), desligar)];
}
function postsDoTikTok() {
  if (!dados.tiktok?.ligado || !dados.tiktok.posts?.length) return [];
  return [el('h2', {textContent: 'TikTok'}), el('div', {className: 'etapas'}, ...(dados.tiktok.posts || []).map(p => el('div', {className: 'cartao'}, el('h3', {textContent: (p.legenda || 'Sem legenda').slice(0, 80)}),
      el('p', {className: 'fraco', textContent: new Date(p.publicado).toLocaleDateString('pt-BR') + ' · ' + numeroBr(p.numeros.views) + ' visualizações · ' + numeroBr(p.numeros.likes) + ' curtidas · ' + numeroBr(p.numeros.comments) + ' comentários · ' + numeroBr(p.numeros.shares) + ' compartilhamentos'}), p.link ? linkFora(p.link, 'Ver no TikTok') : '')))];
}
function rascunhoTikTok(g) {
  const t = dados.tiktok;
  if (!t?.ligado) return [];
  const e = t.envios[g.id];
  if (e?.estado === 'enviando') return [el('p', {textContent: 'Mandando para o TikTok…'})];
  return [...(e?.estado === 'rascunho' ? [el('p', {textContent: 'Está nos avisos do seu TikTok. Abra lá para revisar e postar. ' + e.erro})] : e ? [el('p', {textContent: e.erro})] : []),
    el('p', {}, el('button', {textContent: e ? 'Mandar de novo para o TikTok' : 'Mandar rascunho para o TikTok', onclick: () =>
      confirm('Quem aparece no vídeo autorizou este post?\n\nO vídeo vai como rascunho. Só aparece para os outros quando você publicar dentro do TikTok.') && enviar('/api/tiktok_rascunho', {montagem: g.id, autorizado: true}, 'Mandando para o TikTok')}))];
}
