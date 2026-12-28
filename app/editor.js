// Editor: um Reel aberto cena por cena. A tela mexe na "edicao"; quem transforma em video e o servidor.
let ed = null;   // {id, edicao, material, opcoes, passado: [], cena, texto, parte, mudou}
let trilhasEd = null, climaEd = '', achadasEd = null, buscaEd = '', tipoSomEd = 'musica', tocandoEd = '';
let palcoEd = null, painelEd = null, ouvidoEd = null, esperaEd = null, vezEd = 0;

const copiaDe = x => JSON.parse(JSON.stringify(x));
const duraEd = () => ed.edicao.cenas.reduce((t, c) => t + c.dura, 0);
const comecoDa = i => ed.edicao.cenas.slice(0, i).reduce((t, c) => t + c.dura, 0);
const arred = (n, casas = 2) => +(+n).toFixed(casas);
const NOTAS = {misterio: 'Mistério', emocao: 'Emoção', humor: 'Humor', ousado: 'Ousado', arte: 'Arte', real: 'Dia a dia', moda: 'Moda', aleatorio: 'Aleatório'};
const CAMERAS = {
  parada: ['Parada', null], perto: ['Chegar perto', [1, 1.15, .5, .5, .5, .5]], longe: ['Afastar', [1.15, 1, .5, .5, .5, .5]],
  direita: ['Deslizar para a direita', [1.15, 1.15, 0, 1, .5, .5]], esquerda: ['Deslizar para a esquerda', [1.15, 1.15, 1, 0, .5, .5]],
  sobe: ['Subir', [1.15, 1.15, .5, .5, 1, 0]], desce: ['Descer', [1.15, 1.15, .5, .5, 0, 1]]};
const LADOS = ['z1', 'z2', 'x1', 'x2', 'y1', 'y2'];
const cameraDe = l => l && Object.fromEntries(LADOS.map((k, i) => [k, l[i]]));

function abrirEditor(q) {   // q = {id} de um Reel, ou {projeto, midias} para comecar do zero
  if (ed?.mudou && !confirm('Você tem uma edição que ainda não salvou. Descartar e abrir outra?')) return;
  ed = {pedido: q}; irPara('editor');
}
async function buscarEdicao(c) {
  const q = ed.pedido;
  c.replaceChildren(el('div', {className: 'editor abrindo'}, esperandoAqui('Abrindo o Reel…')));
  try {
    const r = await fetch('/api/editor?' + new URLSearchParams(q)), j = await r.json();
    if (!r.ok) throw Error(j.erro);
    if (ed?.pedido !== q) return;
    ed = {...j, id: q.id || null, passado: [], cena: 0, texto: 0, parte: 'cena', mudou: !q.id};
    if (aba === 'editor') montarEditor(c);
  } catch (e) {
    if (ed?.pedido !== q) return;
    ed = null; c.replaceChildren(el('p', {textContent: 'Não consegui abrir: ' + e.message}), el('button', {textContent: 'Voltar aos Reels', onclick: () => irPara('reels')}));
  }
}
function guardarRascunho() {try {localStorage.setItem('edicao', JSON.stringify({...ed, passado: []}))} catch {}}
function lembrarRascunho() {   // recarregar a pagina nao perde o que a pessoa estava fazendo
  try {const x = JSON.parse(localStorage.getItem('edicao')); if (x?.edicao && x.mudou && dados.trabalhos.some(t => t.pasta === x.edicao.projeto)) ed = x} catch {}
  return ed;
}
function editor(c) {
  if (!ed && !lembrarRascunho()) return c.replaceChildren(el('p', {textContent: 'Escolha um Reel e toque em "Editar", ou marque fotos e vídeos na aba Mídia.'}),
    el('div', {className: 'linha'}, el('button', {className: 'principal', textContent: 'Ver os Reels', onclick: () => irPara('reels')}), el('button', {textContent: 'Abrir a Mídia', onclick: () => irPara('videos')})));
  if (ed.pedido) {if (!ed.buscando) {ed.buscando = true; buscarEdicao(c)} return}
  if (!c.querySelector('.editor')) montarEditor(c);
}

// ---------- mudar, desfazer e tempos ----------
let ultimaMudanca = ['', 0];
function mudar(f, oque = '') {   // oque: arrastar uma regua e uma mudanca so para o Desfazer
  const agora = Date.now();
  if (!oque || ultimaMudanca[0] !== oque || agora - ultimaMudanca[1] > 1500) {ed.passado.push(copiaDe({e: ed.edicao, cena: ed.cena, texto: ed.texto})); if (ed.passado.length > 60) ed.passado.shift()}
  ultimaMudanca = [oque, agora]; f(ed.edicao); ed.mudou = true; guardarRascunho(); pedirAmostra();
  if (!oque) desenharEditor(); else desenharFita();
}
function desfazer() {
  const p = ed.passado.pop(); if (!p) return;
  ed.edicao = p.e; ed.cena = p.cena; ed.texto = p.texto; ultimaMudanca = ['', 0]; guardarRascunho(); pedirAmostra(); desenharEditor();
}
function empurrar(onde, quanto) {   // uma cena cresceu ou encolheu: os textos depois dela andam junto
  const anda = t => t == null || t < onde - .05 ? t : arred(Math.max(0, t + quanto), 3);
  for (const t of ed.edicao.textos) {t.de = anda(t.de); t.ate = anda(t.ate); t.segunda = anda(t.segunda)}
}
function mudarDura(i, nova) {
  const c = ed.edicao.cenas[i], antes = c.dura, m = ed.material[c.midia];
  c.dura = arred(m?.dura ? Math.min(nova, m.dura / c.vel) : nova);
  if (m?.dura) c.inicio = arred(Math.min(c.inicio, Math.max(0, m.dura - c.dura * c.vel)));
  if (c.vira != null) c.vira = arred(Math.min(c.vira, Math.max(.2, c.dura - .3)));
  empurrar(comecoDa(i) + antes, c.dura - antes);
}
function cenaNova(id) {
  const m = ed.material[id];
  return m.dura ? {midia: +id, dura: arred(Math.min(3, m.dura)), entrada: 'seco', camera: null, inicio: m.comeco || 0, vel: 1}
    : {midia: id, dura: 2.5, entrada: 'seco', camera: null, efeito: 'parada', foco: m.foco, pontos: m.pontos, perto: .46, vira: null, verso: 'anterior'};
}
function naBatida(batidas) {   // cada corte vai para a batida mais proxima
  const fins = []; let t = 0;
  for (const c of ed.edicao.cenas) fins.push(t += c.dura);
  let antes = 0, mexeu = 0;
  fins.forEach((fim, i) => {
    const b = batidas.filter(x => x > antes + .35).reduce((a, x) => a === null || Math.abs(x - fim) < Math.abs(a - fim) ? x : a, null);
    const c = ed.edicao.cenas[i], novo = b !== null && Math.abs(b - fim) < 1.2 ? b : Math.max(fim, antes + .35);
    if (Math.abs(novo - antes - c.dura) > .02) {mudarDura(i, novo - antes); mexeu++}
    antes += c.dura;
  });
  return mexeu;
}

// ---------- amostra ----------
function pedirAmostra(ja) {
  clearTimeout(esperaEd); const minha = ++vezEd;
  recadoEd('Preparando a amostra…'); cobrir(palcoEd.parentNode, palcoEd.getAttribute('src') ? 'Atualizando a amostra…' : 'Preparando a amostra…');
  esperaEd = setTimeout(async () => {
    try {
      const r = await fetch('/api/editor_ver', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({id: ed.id, edicao: ed.edicao})}), j = await r.json();
      if (minha !== vezEd) return;
      if (!r.ok) throw Error(j.erro);
      recadoEd('');
      const novo = '/amostra/' + j.nome;
      if (palcoEd.getAttribute('src') === novo) cobrir(palcoEd.parentNode); else {palcoEd.onloadeddata = () => minha === vezEd && cobrir(palcoEd.parentNode); const t = palcoEd.currentTime, tocava = !palcoEd.paused; palcoEd.src = novo; palcoEd.currentTime = Math.min(t, Math.max(0, j.dura - .2)); if (tocava) palcoEd.play().catch(() => {})}
    } catch (e) {if (minha === vezEd) {recadoEd('Amostra: ' + e.message); cobrir(palcoEd.parentNode)}}
  }, ja ? 0 : 900);
}
function recadoEd(t) {const r = document.querySelector('.editor .recado-ed'); if (r) r.textContent = t || 'Linha do tempo · ' + plural(ed.edicao.cenas.length, 'cena', 'cenas')}
const relogioEd = v => String(Math.floor(v / 60)).padStart(2, '0') + ':' + String(Math.floor(v % 60)).padStart(2, '0');
function musicaDaAmostra() {   // a musica do Instagram toca ao lado, junto com o video
  const m = ed.edicao.musica, src = m ? '/musica/' + m.id : '';
  if ((ouvidoEd.getAttribute('src') || '') === src) return;
  ouvidoEd.pause(); if (src) {ouvidoEd.src = src; if (!palcoEd.paused) seguirVideo()} else ouvidoEd.removeAttribute('src');
}
const seguirVideo = () => {if (!ouvidoEd.getAttribute('src')) return; if (ouvidoEd.readyState && Math.abs(ouvidoEd.currentTime - palcoEd.currentTime) > .12) ouvidoEd.currentTime = palcoEd.currentTime; ouvidoEd.play().catch(() => {})};

// ---------- pecas da tela ----------
const fichaEd = (texto, ligado, f) => {const b = el('button', {type: 'button', textContent: texto, onclick: f}); b.setAttribute('aria-pressed', !!ligado); return b};
const fichasEd = (opcoes, atual, f) => el('div', {className: 'linha'}, ...Object.entries(opcoes).map(([k, t]) => fichaEd(t, k === atual, () => f(k))));
function reguaEd(nome, valor, min, max, passo, mostra, f) {
  const i = el('input', {type: 'range', min, max, step: passo, value: valor}), n = el('span', {className: 'fraco', textContent: mostra(+valor)});
  i.oninput = () => {n.textContent = mostra(+i.value); mudar(() => f(+i.value), nome + ed.cena + ed.texto)}; i.onchange = () => {i.blur(); desenharEditor()};
  return el('label', {className: 'regua'}, nome, i, n);
}
const imagemEd = id => {const m = ed.material[id]; return !m ? el('span', {className: 'sem-foto'}) : m.dura ? (m.capa ? el('img', {src: '/capa/' + m.capa, alt: m.nome}) : el('span', {className: 'sem-foto', textContent: 'vídeo'})) : el('img', {src: '/miniatura/' + id, alt: m.nome, loading: 'lazy'})};
const segundosEd = v => s(v), porcento = v => Math.round(v) + '%';

function montarEditor(c) {
  palcoEd = el('video', {controls: true, playsInline: true, loop: true, preload: 'auto'}); ouvidoEd = el('audio', {preload: 'auto'}); painelEd = el('div', {className: 'painel-ed'});
  palcoEd.onplay = palcoEd.onseeked = () => {if (!palcoEd.paused) seguirVideo()}; palcoEd.onpause = () => ouvidoEd.pause();
  ouvidoEd.onerror = () => {if (ouvidoEd.getAttribute('src')) avisar('O Instagram não deixou ouvir esta música aqui. Ela ainda pode ir no post.')};
  const tempo = el('span'), toque = el('button', {ariaLabel: 'Tocar ou pausar', onclick: () => palcoEd.paused ? palcoEd.play().catch(() => {}) : palcoEd.pause()}, icone('tocar', 18));
  palcoEd.ontimeupdate = palcoEd.onloadedmetadata = () => {tempo.textContent = relogioEd(palcoEd.currentTime) + ' / ' + relogioEd(palcoEd.duration || duraEd())}; tempo.textContent = '00:00 / ' + relogioEd(duraEd());
  c.replaceChildren(el('div', {className: 'editor'}, el('div', {className: 'celular'},
    el('div', {className: 'detalhe'}, el('span', {className: 'miolo'}, el('strong', {textContent: linhaUnica(ed.edicao.textos[0]?.texto) || nomeDe(ed.edicao.projeto)}), el('small', {textContent: 'Rascunho de edição'})), el('span', {className: 'selo', textContent: '9:16'})),
    el('div', {className: 'tela-ed'}, palcoEd, ouvidoEd), el('div', {className: 'tocador'}, toque, tempo, el('p', {className: 'fraco recado-ed', role: 'status'})),
    el('div', {className: 'linha-tempo'}, el('div', {className: 'marcas'}), el('div', {className: 'fita'}))), painelEd), acaoFixa('Continuar para publicar', continuarEd));
  desenharEditor(); pedirAmostra(true);
}
function desenharFita() {
  const fita = document.querySelector('.editor .fita'), lado = fita.scrollLeft, e = ed.edicao, volta = $('desfazer-ed');
  if (volta) volta.disabled = !ed.passado.length;
  document.querySelector('.editor .marcas').replaceChildren(...[0, 1, 2, 3].map(i => el('span', {textContent: relogioEd(duraEd() * i / 3)})));
  fita.replaceChildren(...e.cenas.map((c, i) => {
    const b = el('button', {onclick: () => {ed.cena = i; ed.parte = 'cena'; if (palcoEd.duration) palcoEd.currentTime = Math.min(comecoDa(i) + .05, palcoEd.duration); desenharEditor()}}, imagemEd(c.midia), s(c.dura));
    b.setAttribute('aria-label', 'Cena ' + (i + 1)); b.setAttribute('aria-pressed', i === ed.cena); return b}),
    el('button', {className: 'mais', textContent: '+', ariaLabel: 'Adicionar cena', onclick: () => {ed.parte = 'nova'; desenharEditor()}}));
  fita.scrollLeft = lado;
}
function desenharEditor() {
  const e = ed.edicao; ed.cena = Math.max(0, Math.min(ed.cena, e.cenas.length - 1)); ed.texto = Math.max(0, Math.min(ed.texto, e.textos.length - 1));
  desenharFita(); musicaDaAmostra();
  const abertos = [...painelEd.querySelectorAll('details')].map(d => d.open && d.firstChild.textContent);
  const partes = {cena: ['Cortar', 'cortar', 'Cena ' + (ed.cena + 1)], som: ['Áudio', 'musica', 'Música e som'], textos: ['Legendas', 'texto', 'Textos e legendas'], cor: ['Ajustes', 'ajustes', 'Cor e filtro']};
  painelEd.replaceChildren(el('div', {className: 'ferramentas'}, ...Object.entries(partes).map(([k, [t, desenho]]) => {const b = ferramenta(desenho, t, () => {ed.parte = k; desenharEditor()}); b.setAttribute('aria-pressed', ed.parte === k); return b})),
    ...(partes[ed.parte] ? [el('h2', {textContent: partes[ed.parte][2]})] : []), ...{cena: parteCena, nova: parteNova, textos: parteTextos, som: parteSom, cor: parteCor}[ed.parte](),
    el('div', {className: 'linha fim-ed'}, el('button', {textContent: 'Salvar Reel', onclick: salvarEdicao}), el('button', {textContent: 'Sair sem salvar', onclick: () => {if (!ed.mudou || confirm('Sair sem salvar? As mudanças se perdem.')) {ed = null; localStorage.removeItem('edicao'); irPara('reels')}}})));
  painelEd.querySelectorAll('details').forEach(d => {if (abertos.includes(d.firstChild.textContent)) d.open = true});
}
let salvandoEd = false;
async function guardarEdicao() {   // dois toques seguidos nao podem virar dois Reels
  if (salvandoEd) return; salvandoEd = true;
  try {
    const r = await enviar('/api/editor_salvar', {id: ed.id, edicao: ed.edicao}, 'Salvo. O Reel em tamanho cheio fica pronto em cerca de 1 minuto.'); if (!r) return;
    ed = null; localStorage.removeItem('edicao'); return r;
  } finally {salvandoEd = false}
}
async function salvarEdicao() {if (await guardarEdicao()) {grupoReel = 'editados'; irPara('reels')}}
async function continuarEd() {   // sem mudanca, publica o proprio Reel; com mudanca, salva e segue com o novo
  if (!ed?.edicao) return;
  if (ed.id && !ed.mudou) {const id = ed.id; ed = null; localStorage.removeItem('edicao'); return abrirPublicar(id)}
  const r = await guardarEdicao(); if (r) r.id ? abrirPublicar(r.id) : irPara('reels');
}

// ---------- cena ----------
function parteCena() {
  const i = ed.cena, c = ed.edicao.cenas[i], o = ed.opcoes, m = ed.material[c.midia], n = ed.edicao.cenas.length;
  if (!m) return [el('p', {textContent: 'O arquivo desta cena foi apagado do trabalho. Troque ou apague a cena.'}), ...botoesDaCena(i, n)];
  const partes = [...botoesDaCena(i, n), reguaEd('Duração', c.dura, .3, m.dura ? arred(Math.min(30, m.dura / c.vel), 1) : 15, .1, segundosEd, v => mudarDura(i, v))];
  if (m.dura) {
    partes.push(reguaEd('Começar em', c.inicio, 0, arred(Math.max(.1, m.dura - c.dura * c.vel), 1), .1, segundosEd, v => {c.inicio = v}),
      el('h3', {textContent: 'Velocidade'}), fichasEd({'0.5': 'Lenta', 1: 'Normal', 1.5: '1,5x', 2: '2x', 3: '3x', 5: '5x', 10: '10x', 20: '20x'}, String(c.vel), v => mudar(() => {c.vel = +v; mudarDura(i, c.dura)})));
  } else {
    partes.push(el('h3', {textContent: 'Efeito da foto'}), fichasEd(o.efeito, c.efeito, k => mudar(() => {c.efeito = k; if (o.minimo[k] > c.dura) mudarDura(i, o.minimo[k])})));
    if (o.constroi.includes(c.efeito)) partes.push(reguaEd('Foto inteira em', c.vira ?? arred(c.dura * .7, 1), .5, Math.max(.6, arred(c.dura - .3, 1)), .1, segundosEd, v => {c.vira = v}));
    if (o.verso.includes(c.efeito)) partes.push(el('p', {className: 'fraco', textContent: 'O que aparece antes de esta foto surgir:'}), fichasEd({anterior: 'A foto da cena anterior', lapis: 'Esta foto como desenho a lápis'}, c.verso, k => mudar(() => {c.verso = k})));
    if (c.efeito === 'detalhe') partes.push(reguaEd('Aproximação', Math.round(100 - c.perto * 100), 0, 85, 1, porcento, v => {c.perto = arred(1 - v / 100)}));
    partes.push(...enquadrar(c));
  }
  partes.push(...parteCamera(c));
  if (i) partes.push(el('h3', {textContent: 'Como esta cena entra'}), fichasEd(o.entrada, c.entrada, k => mudar(() => {c.entrada = k})),
    el('button', {textContent: 'Usar esta entrada em todas as cenas', onclick: () => mudar(e => e.cenas.forEach(x => {x.entrada = c.entrada}))}));
  return partes;
}
function botoesDaCena(i, n) {
  const troca = d => mudar(e => {[e.cenas[i], e.cenas[i + d]] = [e.cenas[i + d], e.cenas[i]]; ed.cena = i + d});
  return [el('div', {className: 'linha'}, el('button', {textContent: '‹ Antes', disabled: !i, onclick: () => troca(-1)}), el('button', {textContent: 'Depois ›', disabled: i === n - 1, onclick: () => troca(1)}),
    el('button', {textContent: 'Trocar imagem', onclick: () => {ed.parte = 'nova'; ed.trocar = true; desenharEditor()}}),
    el('button', {textContent: 'Duplicar', onclick: () => mudar(e => {const c = e.cenas[i]; empurrar(comecoDa(i + 1), c.dura); e.cenas.splice(i + 1, 0, copiaDe(c)); ed.cena = i + 1})}),
    el('button', {textContent: 'Apagar cena', disabled: n === 1, onclick: () => mudar(e => {const a = comecoDa(i), d = e.cenas[i].dura; for (const t of e.textos) for (const k of ['de', 'ate', 'segunda']) if (t[k] != null && t[k] > a) t[k] = arred(Math.max(a, t[k] - d), 3); e.cenas.splice(i, 1)})}))];
}
function enquadrar(c) {   // toque na foto: o ponto que nao pode ficar de fora
  const detalhe = c.efeito === 'detalhe', p = detalhe ? c.pontos[0] || c.foco : c.foco, marca = el('span', {className: 'alvo'});
  marca.style.left = p[0] * 100 + '%'; marca.style.top = p[1] * 100 + '%';
  const foto = el('div', {className: 'enquadrar'}, el('img', {src: '/miniatura/' + c.midia, alt: 'Toque para escolher o centro'}), marca);
  foto.onclick = e => {const r = foto.getBoundingClientRect(), q = [arred(Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)), 3), arred(Math.min(1, Math.max(0, (e.clientY - r.top) / r.height)), 3)];
    mudar(() => {if (detalhe) c.pontos = [q, ...c.pontos.slice(1)]; else c.foco = q})};
  return [el('h3', {textContent: 'Enquadramento'}), el('p', {className: 'fraco', textContent: detalhe ? 'Toque no pedaço que você quer ver de perto.' : 'Toque no ponto que deve ficar no centro.'}), foto];
}
function parteCamera(c) {
  const igual = Object.entries(CAMERAS).find(([, [, l]]) => l && c.camera && LADOS.slice(2).every((k, i) => c.camera[k] === l[i + 2]) && Math.sign(l[1] - l[0]) === Math.sign(c.camera.z2 - c.camera.z1))?.[0];
  const partes = [el('h3', {textContent: 'Movimento de câmera'}), fichasEd(Object.fromEntries(Object.entries(CAMERAS).map(([k, [t]]) => [k, t])), c.camera ? igual || '' : 'parada', k => mudar(() => {c.camera = cameraDe(CAMERAS[k][1])}))];
  if (!c.camera) return partes;
  const forca = Math.round((Math.max(c.camera.z1, c.camera.z2) - 1) * 100);
  if (igual) partes.push(reguaEd('Força', forca, 2, 100, 1, porcento, v => {const l = CAMERAS[igual][1]; if (l[0] > 1) c.camera.z1 = arred(1 + v / 100); if (l[1] > 1) c.camera.z2 = arred(1 + v / 100)}));
  const nomes = {z1: 'Zoom no começo', z2: 'Zoom no fim', x1: 'Lado no começo', x2: 'Lado no fim', y1: 'Altura no começo', y2: 'Altura no fim'};
  partes.push(el('details', {}, el('summary', {textContent: 'Ajuste fino do movimento'}), ...LADOS.map(k => k[0] === 'z' ? reguaEd(nomes[k], Math.round(c.camera[k] * 100), 100, 300, 1, porcento, v => {c.camera[k] = v / 100}) : reguaEd(nomes[k], Math.round(c.camera[k] * 100), 0, 100, 1, porcento, v => {c.camera[k] = v / 100}))));
  const mexem = ed.edicao.cenas.filter(x => x.camera).length;
  if (mexem > 2 && mexem > ed.edicao.cenas.length / 2) partes.push(el('p', {className: 'fraco', textContent: 'Dica: ' + mexem + ' cenas já têm movimento. Em uma ou duas ele chama mais atenção.'}));
  return partes;
}
function parteNova() {
  const trocar = ed.trocar, sair = () => {ed.trocar = false; ed.parte = 'cena'; desenharEditor()};
  return [el('h3', {textContent: trocar ? 'Trocar a imagem da cena ' + (ed.cena + 1) : 'Adicionar depois da cena ' + (ed.cena + 1)}), el('div', {className: 'fotos'}, ...Object.keys(ed.material).map(id => el('button', {onclick: () => {ed.trocar = false; ed.parte = 'cena'; mudar(e => {
    const nova = cenaNova(id), i = ed.cena;
    if (trocar) {const d = e.cenas[i].dura; e.cenas[i] = {...nova, dura: nova.dura, entrada: e.cenas[i].entrada, camera: e.cenas[i].camera}; const fim = nova.dura; e.cenas[i].dura = d; if (ed.material[id].dura && d > ed.material[id].dura) mudarDura(i, fim)}
    else {empurrar(comecoDa(i + 1), nova.dura); e.cenas.splice(i + 1, 0, nova); ed.cena = i + 1}
  })}}, imagemEd(id), ed.material[id].dura ? 'vídeo ' + s(ed.material[id].dura) : 'foto'))),
    el('div', {className: 'linha', style: 'margin-top:12px'}, el('button', {textContent: 'Cancelar', onclick: sair}), el('button', {textContent: 'Trazer mais da Mídia', onclick: () => irPara('videos')}))];
}

// ---------- textos ----------
function parteTextos() {
  const e = ed.edicao, t = e.textos[ed.texto], o = ed.opcoes, total = arred(duraEd());
  const novo = el('button', {textContent: '+ Novo texto', onclick: () => mudar(() => {e.textos.push({tipo: 'frase', texto: 'Seu texto', de: arred(comecoDa(ed.cena)), ate: total, segunda: null, bate: false, estilo: e.estilo, cor: 'auto', tamanho: 100, altura: 25}); ed.texto = e.textos.length - 1})});
  const fala = Object.values(ed.material).some(m => m.dura) || (dados.sons || []).some(x => x.tipo === 'voz' && x.id === e.trilha) ? [el('button', {textContent: 'Legendar a fala', onclick: legendarEd})] : [];
  const lista = el('div', {className: 'linha'}, ...e.textos.map((x, i) => fichaEd((x.texto || 'vazio').replace(/\n/g, ' ').slice(0, 24), i === ed.texto, () => {ed.texto = i; if (palcoEd.duration) palcoEd.currentTime = Math.min(x.de + .2, palcoEd.duration); desenharEditor()})), novo, ...fala);
  if (!t) return [lista, el('p', {className: 'fraco', textContent: 'Este Reel está sem texto.'})];
  const escrever = el('textarea', {value: t.texto, rows: 3, maxLength: 80, className: 'larga'}); escrever.setAttribute('aria-label', 'Texto');
  escrever.oninput = () => {   // redesenhar ao sair do campo engoliria o clique que veio logo depois
    const linhas = t.texto.includes('\n'), onde = escrever.selectionStart; mudar(() => {t.texto = escrever.value}, 'texto' + ed.texto);
    lista.children[ed.texto].textContent = (t.texto || 'vazio').replace(/\n/g, ' ').slice(0, 24);
    if (linhas !== t.texto.includes('\n')) {desenharEditor(); const novo = painelEd.querySelector('textarea'); novo.focus(); novo.setSelectionRange(onde, onde)}
  };
  const partes = [lista, escrever, el('p', {className: 'fraco', textContent: 'Até 80 letras e 4 linhas.'}), reguaEd('Aparece em', t.de, 0, total, .1, segundosEd, v => {t.de = v; if (t.ate < v + .3) t.ate = arred(Math.min(total, v + 1))}), reguaEd('Some em', t.ate, 0, total, .1, segundosEd, v => {t.ate = v})];
  if (t.texto.includes('\n') && t.tipo === 'frase') partes.push(el('div', {className: 'linha'}, fichaEd('As linhas entram juntas', t.segunda == null, () => mudar(() => {t.segunda = null})), fichaEd('A segunda linha entra depois', t.segunda != null, () => mudar(() => {t.segunda = arred((t.de + t.ate) / 2)}))),
    ...(t.segunda != null ? [reguaEd('Segunda linha em', t.segunda, 0, total, .1, segundosEd, v => {t.segunda = v})] : []));
  partes.push(el('div', {className: 'linha'}, fichaEd('Entrar com impacto', t.bate, () => mudar(() => {t.bate = !t.bate})), el('button', {textContent: 'Apagar este texto', onclick: () => mudar(() => {e.textos.splice(ed.texto, 1)})})),
    el('h3', {textContent: 'Tipo'}), fichasEd(o.tipo, t.tipo, k => mudar(() => {t.altura = k === 'frase' ? 25 : 0; t.tipo = k; if (k === 'meme' && !e.moldura) e.moldura = 'claro'; if (k === 'meme') t.claro = e.moldura === 'claro'})));
  if (t.tipo === 'frase') {
    const letras = fichasEd(o.estilo, t.estilo, k => mudar(() => {t.estilo = k})); Object.keys(o.estilo).forEach((k, i) => {letras.children[i].style.fontFamily = 'letra-' + k}); fontesEd();
    partes.push(el('h3', {textContent: 'Letra'}), letras, el('h3', {textContent: 'Cor'}), fichasEd(o.cor, t.cor, k => mudar(() => {t.cor = k})), reguaEd('Tamanho', t.tamanho, 40, 200, 5, porcento, v => {t.tamanho = v}), reguaEd('Altura na tela', t.altura, 5, 95, 1, porcento, v => {t.altura = v}));
  } else partes.push(reguaEd('Subir ou descer', t.altura, -60, 60, 1, porcento, v => {t.altura = v}));
  return partes;
}
function fontesEd() {for (const k in ed.opcoes.estilo) if (![...document.fonts].some(f => f.family === 'letra-' + k)) document.fonts.add(new FontFace('letra-' + k, 'url(/fonte/' + k + ')'))}
async function legendarEd() {
  try {
    const r = await fetch('/api/editor_legendas', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({id: ed.id, edicao: ed.edicao})}), j = await r.json();
    if (!r.ok) throw Error(j.erro);
    if (!j.legendas.length) return avisar(j.ouvindo ? 'Ainda estou ouvindo a fala. Tente de novo em 1 minuto.' : 'Não encontrei fala neste Reel.');
    mudar(e => {for (const [de, ate, texto] of j.legendas) e.textos.push({tipo: 'frase', texto, de, ate, segunda: null, bate: false, estilo: 'limpo', cor: 'branco', tamanho: 80, altura: 72})});
    avisar(plural(j.legendas.length, 'legenda criada', 'legendas criadas') + '. Confira e corrija.');
  } catch (e) {avisar('Não consegui: ' + e.message)}
}

// ---------- musica e som ----------
function parteSom() {
  const e = ed.edicao, sons = dados.sons || [], atual = sons.find(x => x.id === e.trilha);
  const semLista = !trilhasEd?.length; if (!trilhasEd) {trilhasEd = []; fetch('/api/trilhas').then(r => r.json()).then(j => {trilhasEd = j.musicas; if (ed?.edicao && ed.parte === 'som' && aba === 'editor') desenharEditor()}).catch(() => {trilhasEd = null})}
  const medida = m => trilhasEd.find(x => x.id === m?.id), batidas = medida(e.musica)?.batidas || [];
  const por = m => mudar(() => {e.musica = m && {id: m.id, titulo: m.titulo, autor: m.autor, tipo: m.tipo, duracao: m.duracao}});
  const climas = [...new Set(trilhasEd.flatMap(m => m.climas))], lista = achadasEd || trilhasEd.filter(m => !climaEd || m.climas.includes(climaEd)).slice(0, 40);
  const campo = el('input', {placeholder: 'Nome da música ou do artista', value: buscaEd, maxLength: 60}); campo.setAttribute('aria-label', 'Buscar música'); campo.oninput = () => {buscaEd = campo.value};
  const busca = el('form', {className: 'linha'}, campo, el('button', {textContent: 'Buscar'}));
  busca.onsubmit = async x => {x.preventDefault(); campo.blur(); if (!buscaEd.trim()) {achadasEd = null; return desenharEditor()}
    try {const r = await fetch('/api/musicas?' + new URLSearchParams({q: buscaEd})), j = await r.json(); if (!r.ok) throw Error(j.erro); achadasEd = j.musicas; if (!achadasEd.length) avisar('Não achei essa música liberada para usar por aqui.')} catch (y) {avisar(y.message)} desenharEditor()};
  const linha = m => {const usa = e.musica?.id === m.id; return el('div', {className: 'item-lista'}, el('button', {className: tocandoEd === m.id && chegandoEd ? 'gira' : '', textContent: tocandoEd === m.id ? '❚❚' : '▶', ariaLabel: 'Ouvir ' + m.titulo, onclick: () => provarEd(m.id)}),
    el('span', {className: 'miolo'}, el('strong', {textContent: m.titulo}), el('small', {textContent: [m.autor, m.bpm ? Math.round(m.bpm) + ' batidas por minuto' : ''].filter(Boolean).join(' · ')})), fichaEd(usa ? '✓ Usando' : 'Usar', usa, () => {pararProvaEd(); por(usa ? null : m)}))};
  const partes = [el('h3', {textContent: 'Música do Instagram'}), el('p', {}, e.musica ? 'Agora: ' + nomeDaMusica(e.musica) : 'Nenhuma música escolhida.')];
  if (e.musica) partes.push(el('div', {className: 'linha'}, el('button', {textContent: 'Tirar a música', onclick: () => por(null)}), ...(batidas.length ? [el('button', {textContent: 'Encaixar os cortes na batida', onclick: () => mudar(() => {const n = naBatida(batidas); avisar(n ? plural(n, 'corte ajustado', 'cortes ajustados') + ' à batida.' : 'Os cortes já estão na batida.')})})] : [])),
    el('p', {className: 'fraco', textContent: (batidas.length ? '' : 'Ainda não medi a batida desta música, então os cortes não se ajustam sozinhos. ') + 'O Instagram toca a música desde o começo dela.'}));
  partes.push(el('div', {className: 'linha'}, fichaEd('Todas', !climaEd && !achadasEd, () => {climaEd = ''; achadasEd = null; desenharEditor()}), ...climas.map(k => fichaEd(NOTAS[k] || k, climaEd === k && !achadasEd, () => {climaEd = k; achadasEd = null; desenharEditor()}))), busca, semLista && !achadasEd ? esperandoAqui('Trazendo as músicas…') : el('div', {className: 'lista rola'}, ...lista.map(linha)));

  const usar = id => mudar(() => {e.trilha = id; e.trilha_inicio = 0});
  partes.push(el('h3', {textContent: 'Seu próprio áudio'}), el('div', {className: 'linha'}, fichaEd('Nenhum', !atual, () => usar(null)), ...sons.map(t => fichaEd((t.tipo === 'voz' ? 'Narração: ' : 'Música: ') + t.nome, t.id === e.trilha, () => usar(t.id)))));
  if (atual) partes.push(reguaEd('Volume do áudio', e.vol_trilha, 0, 100, 1, porcento, v => {e.vol_trilha = v}), ...(atual.duracao > 5 ? [reguaEd('Começar em', e.trilha_inicio, 0, Math.floor(atual.duracao - 3), 1, segundosEd, v => {e.trilha_inicio = v})] : []),
    el('p', {}, el('button', {textContent: 'Apagar este áudio do aplicativo', onclick: async () => {if (confirm('Apagar o áudio "' + atual.nome + '"?') && await enviar('/api/som_apagar', {id: atual.id}, 'Áudio apagado')) usar(null)}})));
  const arquivo = el('input', {type: 'file', accept: 'audio/*,.mp3,.m4a,.wav,.ogg,.opus', className: 'larga'}); arquivo.setAttribute('aria-label', 'Arquivo de áudio');
  arquivo.onchange = async () => {const f = arquivo.files[0]; if (!f) return; if (f.size > 4e7) return avisar('O áudio precisa ter até 40 MB.'); avisar('Enviando o áudio…');
    try {const r = await fetch('/api/som?' + new URLSearchParams({nome: f.name.replace(/\.[^.]+$/, ''), tipo: tipoSomEd}), {method: 'POST', headers: {'Content-Type': 'application/octet-stream'}, body: f}), j = await r.json(); if (!r.ok) throw Error(j.erro); arquivo.blur(); await carregar(true); usar(dados.sons[0].id); avisar('Áudio guardado')} catch (x) {avisar('Não guardou: ' + x.message)}};
  partes.push(el('details', {}, el('summary', {textContent: 'Adicionar música ou narração'}), fichasEd({musica: 'É música', voz: 'É minha voz'}, tipoSomEd, k => {tipoSomEd = k; desenharEditor()}), arquivo, el('p', {className: 'fraco', textContent: 'Use só áudio seu ou liberado. Música famosa você escolhe na lista acima.'})));
  if (e.cenas.some(c => ed.material[c.midia]?.dura)) partes.push(el('h3', {textContent: 'Som gravado nos vídeos'}), reguaEd('Volume', e.vol_original, 0, 100, 1, porcento, v => {e.vol_original = v}), el('p', {className: 'fraco', textContent: 'Se tocava música de outra pessoa na gravação, deixe em 0: a rede pode silenciar o post.'}));
  return partes;
}
let provaEd = null, chegandoEd = false;   // a musica pode levar alguns segundos para vir
function pararProvaEd() {provaEd?.pause(); provaEd = null; tocandoEd = ''}
function provarEd(id) {
  if (tocandoEd === id) {pararProvaEd(); return desenharEditor()}
  pararProvaEd(); palcoEd.pause(); tocandoEd = id; provaEd = new Audio('/musica/' + id);
  provaEd.onerror = () => {if (tocandoEd === id) {tocandoEd = ''; avisar('O Instagram não deixou ouvir esta agora.'); if (aba === 'editor') desenharEditor()}}; provaEd.onended = () => {tocandoEd = ''; if (aba === 'editor') desenharEditor()};
  chegandoEd = true; provaEd.onplaying = () => {chegandoEd = false; if (aba === 'editor') desenharEditor()};
  provaEd.play().catch(() => {}); desenharEditor();
}

// ---------- cor ----------
function parteCor() {
  const e = ed.edicao, o = ed.opcoes;
  return [el('h3', {textContent: 'Filtro'}), fichasEd(o.visual, e.visual, k => mudar(() => {e.visual = k; e.ajustes = {...o.visuais[k]}})),
    el('h3', {textContent: 'Ajustes'}), ...Object.entries(o.ajustes).map(([k, t]) => reguaEd(t, e.ajustes[k] ?? 0, k === 'vinheta' ? 0 : -100, 100, 1, v => v, v => {e.ajustes[k] = v})),
    el('p', {}, el('button', {textContent: 'Voltar às cores originais', onclick: () => mudar(() => {e.visual = 'natural'; e.ajustes = {...o.visuais.natural}})})),
    el('h3', {textContent: 'Moldura'}), fichasEd(o.moldura, e.moldura, k => mudar(() => {e.moldura = k; e.textos.forEach(t => {if (t.tipo === 'meme') t.claro = k !== 'escuro'})}))];
}
