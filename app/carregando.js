// Carregando: nada fica parado sem explicacao. Linha no topo para cada pedido, faixa com o que o servidor faz, rodinha no botao e na amostra.
let pedidosNoAr = 0, linhaDeEspera = null, botaoTocado = null, tarefas = [], esperaDoServidor = 0, relogioTarefas = null, semRede = false;

const girando = (classe = '') => {const e = document.createElement('span'); e.className = 'girando ' + classe; e.setAttribute('aria-hidden', 'true'); return e};

// ---------- cada pedido ao servidor ----------
document.addEventListener('click', e => {
  const b = e.target.closest?.('button'); if (!b) return;
  if (b.classList.contains('ocupado')) {e.preventDefault(); e.stopImmediatePropagation(); return}      // segundo toque no mesmo pedido
  botaoTocado = b; setTimeout(() => {botaoTocado = null});
}, true);
function comecou() {
  pedidosNoAr++; clearTimeout(linhaDeEspera);
  linhaDeEspera = setTimeout(() => pedidosNoAr && document.body.classList.add('pedindo'), 200);      // resposta rapida nao pisca
  const b = botaoTocado; if (!b) return () => terminou();
  b.classList.add('ocupado'); const t = setTimeout(() => {b.classList.add('gira'); b.setAttribute('aria-busy', 'true')}, 200);
  return () => {clearTimeout(t); b.classList.remove('ocupado', 'gira'); b.removeAttribute('aria-busy'); terminou()};
}
function terminou() {pedidosNoAr = Math.max(0, pedidosNoAr - 1); if (!pedidosNoAr) {clearTimeout(linhaDeEspera); document.body.classList.remove('pedindo')}}
const buscarDeVerdade = window.fetch.bind(window);
window.fetch = (rota, opcoes) => {
  if (/^\/api\/(estado|andamento)$/.test(rota) && (dados || rota.endsWith('andamento'))) return buscarDeVerdade(rota, opcoes);      // as perguntas de rotina ficam em silencio
  const fim = comecou(); return buscarDeVerdade(rota, opcoes).finally(fim);
};
// foto que ainda nao chegou mostra um fundo em movimento
for (const e of ['load', 'error']) document.addEventListener(e, x => x.target.tagName === 'IMG' && x.target.classList.add('veio'), true);

// ---------- o que o servidor esta fazendo ----------
async function verTarefas() {
  clearTimeout(relogioTarefas);
  if (document.hidden) return;
  try {
    const j = await (await buscarDeVerdade('/api/andamento')).json(), antes = tarefas.some(t => t.nome === 'reel');
    tarefas = j.tarefas; esperaDoServidor = j.espera;
    if (antes && !tarefas.some(t => t.nome === 'reel')) carregar();      // acabou um Reel: mostra ja
  } catch {tarefas = []}
  mostrarTarefas();
  if (tarefas.length || preparando()) relogioTarefas = setTimeout(verTarefas, 1500);
}
const preparando = () => dados?.piloto?.[dados.trabalho] === 'montando';
const haQuanto = n => n < 60 ? n + ' s' : Math.floor(n / 60) + ' min ' + n % 60 + ' s';
function tarefaPrincipal() {
  const ordem = ['reel', 'nuvem', 'video', 'ver', 'ouvir', 'musica'], t = [...tarefas].sort((a, b) => ordem.indexOf(a.nome) - ordem.indexOf(b.nome))[0];
  if (t) return {...t, detalhe: [t.passo, t.projeto && t.projeto !== dados?.trabalho ? nomeDe(t.projeto) : '', t.ha > 2 ? 'há ' + haQuanto(t.ha) : '', tarefas.length > 1 ? 'e mais ' + (tarefas.length - 1) : ''].filter(Boolean).join(' · ')};
  if (!preparando()) return null;
  return esperaDoServidor ? {texto: 'Já começo a montar', detalhe: 'Em ' + esperaDoServidor + ' s, caso você ainda vá enviar mais', parte: 1 - esperaDoServidor / 60} : {texto: 'Preparando o próximo Reel', detalhe: 'Escolhendo cenas, frase e música', parte: null};
}
function mostrarTarefas() {
  const f = $('andamento'), t = semRede ? {texto: 'Sem conexão com o servidor', detalhe: 'Tentando de novo sozinho. A janela preta continua aberta?', parte: null} : tarefaPrincipal(), escondida = !t || (!semRede && ['editor', 'artes'].includes(aba));
  f.hidden = escondida; f.classList.toggle('sem-rede', semRede);
  if (!escondida) {
    if (!f.firstChild) f.append(girando(), el('span', {className: 'miolo'}, el('strong'), el('small')), el('span', {className: 'quanto'}, el('span')));
    f.querySelector('strong').textContent = t.texto; f.querySelector('small').textContent = t.detalhe;
    const q = f.querySelector('.quanto'); q.classList.toggle('indo', t.parte == null); q.firstChild.style.width = t.parte == null ? '' : Math.max(4, Math.round(t.parte * 100)) + '%';
  }
  const vaga = document.querySelector('.vaga-do-reel small'); if (vaga) vaga.textContent = t ? t.texto + (t.detalhe ? ' · ' + t.detalhe : '') : '';
}
function conexao(boa) {if (semRede === !boa) return; semRede = !boa; mostrarTarefas()}

// ---------- lugares que esperam conteudo ----------
const vagaDoReel = () => {setTimeout(mostrarTarefas); return el('div', {className: 'cartao vaga-do-reel'}, el('div', {className: 'vaga'}, girando('grande')), el('div', {}, el('strong', {textContent: 'Seu Reel aparece aqui'}), el('small', {className: 'fraco', role: 'status'}), el('span', {className: 'risco'}), el('span', {className: 'risco curto'})))};
const esperandoAqui = texto => el('div', {className: 'esperando-aqui', role: 'status'}, girando('grande'), el('span', {textContent: texto}));
function cobrir(caixa, texto) {   // por cima de uma amostra, sem esconder a anterior
  if (!caixa) return; let c = caixa.querySelector(':scope>.cobre');
  if (!texto) return c?.remove();
  if (!c) {c = el('div', {className: 'cobre', role: 'status'}, girando(), el('span')); caixa.append(c)}
  c.lastChild.textContent = texto;
}
