// Midia: tudo num lugar so. O que ja esta no aplicativo, o que esta na nuvem e o envio do aparelho; marcou, vai para a edicao.
let ondeMidia = 'aqui', marcadas = [], nuvem = null, pastaNuvem = '', daNuvem = new Set(), quantasNuvem = 60, trouxe = null, olhandoNuvem = null;
const imagensNuvem = new Map();   // marcar nao baixa as miniaturas de novo

async function olharNuvem(deNovo) {
  try {const r = await fetch('/api/nuvem' + (deNovo ? '?de_novo' : '')), j = await r.json(); if (!r.ok) throw Error(j.erro); nuvem = j} catch (e) {nuvem = {itens: nuvem?.itens || [], erro: 'Não consegui falar com a nuvem agora.', olhando: false}}
  if (aba === 'videos' && ondeMidia === 'nuvem') desenhar();
  clearTimeout(olhandoNuvem); if (nuvem.olhando) olhandoNuvem = setTimeout(olharNuvem, 1500);
}
const chaveDaMidia = (tipo, x) => tipo === 'foto' ? 'f' + x.id : String(x.id);
function marcar(chave) {marcadas = marcadas.includes(chave) ? marcadas.filter(x => x !== chave) : [...marcadas, chave]; desenhar()}

function acompanharNuvem() {   // o que esta chegando, e a hora em que terminou
  const n = dados.nuvem; if (!n?.total) return;
  const falta = n.total - n.feitos - n.falhas.length;
  if (falta > 0) {$('envio').textContent = 'Trazendo da nuvem: ' + (n.total - falta) + ' de ' + n.total + '. Pode usar o resto do aplicativo.'}
  else if (trouxe) {
    marcadas = [...dados.fotos.filter(f => f.projeto === n.trabalho && !trouxe.antes.has(f.id)).map(f => 'f' + f.id), ...dados.midias.filter(m => m.projeto === n.trabalho && !trouxe.videos.has(m.id)).map(m => String(m.id))];
    trouxe = null; ondeMidia = 'aqui'; $('envio').textContent = n.falhas.length ? 'Não vieram: ' + n.falhas.join(' ') : ''; avisar(plural(n.feitos, 'arquivo chegou', 'arquivos chegaram') + ' da nuvem.');
  }
}
function escolherOnde() {
  const f = (k, t) => {const b = el('button', {textContent: t, onclick: () => {ondeMidia = k; if (k === 'nuvem' && !nuvem) olharNuvem(); desenhar()}}); b.setAttribute('aria-pressed', ondeMidia === k); return b};
  return el('div', {className: 'linha onde'}, f('aqui', 'Neste trabalho'), f('nuvem', nuvem?.itens[0]?.nuvem || 'Nuvem'));
}
function barraDaMidia(texto, ...botoes) {return el('div', {className: 'barra-midia', role: 'status'}, el('strong', {textContent: texto}), ...botoes)}

function daqui(videos, fotos) {
  const validas = marcadas.filter(k => k[0] === 'f' ? fotos.some(f => 'f' + f.id === k) : videos.some(v => String(v.id) === k && v.estado === 'pronto'));
  return validas.length ? [barraDaMidia(plural(validas.length, 'marcada', 'marcadas'), el('button', {className: 'principal', textContent: 'Editar com estas', onclick: () => {marcadas = []; abrirEditor({projeto: dados.trabalho, midias: validas.join(',')})}}), el('button', {textContent: 'Desmarcar', onclick: () => {marcadas = []; desenhar()}}))] : [];
}
function telaDaNuvem(trabalho) {
  if (!nuvem) {olharNuvem(); return [esperandoAqui('Olhando a sua nuvem…')]}
  if (!nuvem.itens.length && nuvem.olhando) return [esperandoAqui('Olhando a sua nuvem… na primeira vez leva alguns segundos.')];
  if (!nuvem.itens.length) return [el('p', {textContent: nuvem.olhando ? 'Olhando a sua nuvem… na primeira vez leva alguns segundos.' : nuvem.erro || 'Não encontrei fotos nem vídeos na nuvem.'}), el('button', {textContent: 'Olhar de novo', onclick: () => olharNuvem(true)})];
  const pastas = new Map(); for (const x of nuvem.itens) pastas.set(x.pasta, (pastas.get(x.pasta) || 0) + 1);
  if (pastaNuvem && !pastas.has(pastaNuvem)) pastaNuvem = '';
  const lista = nuvem.itens.filter(x => !pastaNuvem || x.pasta === pastaNuvem), tem = new Set([...dados.fotos, ...dados.midias].filter(x => x.projeto === trabalho.pasta).map(x => x.nome));
  const q = el('select', {className: 'larga'}, el('option', {value: '', textContent: 'Todas as pastas (' + nuvem.itens.length + ')'}), ...[...pastas].sort().map(([p, n]) => el('option', {value: p, textContent: (p || 'Fora de pasta') + ' (' + n + ')'})));
  q.value = pastaNuvem; q.setAttribute('aria-label', 'Pasta'); q.onchange = () => {pastaNuvem = q.value; quantasNuvem = 60; q.blur(); desenhar()};
  const ocupada = dados.nuvem?.total > dados.nuvem?.feitos + dados.nuvem?.falhas.length;
  const trazer = async () => {const ids = [...daNuvem]; trouxe = {antes: new Set(dados.fotos.map(f => f.id)), videos: new Set(dados.midias.map(m => m.id))}; if (!await enviar('/api/nuvem_trazer', {ids, trabalho: trabalho.pasta}, 'Trazendo para "' + trabalho.nome + '"')) trouxe = null; else {daNuvem = new Set(); desenhar()}};
  return [q, ...(nuvem.erro ? [el('p', {textContent: nuvem.erro})] : []),
    el('div', {className: 'fotos nuvem'}, ...lista.slice(0, quantasNuvem).map(x => {
      const foto = imagensNuvem.get(x.id) || (x.tipo === 'foto' ? el('img', {src: '/nuvem_mini?' + new URLSearchParams({id: x.id}), alt: '', loading: 'lazy'}) : el('span', {className: 'sem-foto', textContent: '▶ vídeo'})); imagensNuvem.set(x.id, foto);
      const b = el('button', {title: x.pasta + '/' + x.nome, onclick: () => {if (daNuvem.has(x.id)) daNuvem.delete(x.id); else if (daNuvem.size < 60) daNuvem.add(x.id); else avisar('No máximo 60 por vez.'); desenhar()}}, foto, el('span', {textContent: (tem.has(x.nome) ? '✓ já está aqui · ' : '') + x.quando.split('-').reverse().join('/') + ' · ' + (x.tamanho > 1e6 ? Math.round(x.tamanho / 1e6) + ' MB' : 'leve')}));
      b.setAttribute('aria-pressed', daNuvem.has(x.id)); return b})),
    ...(lista.length > quantasNuvem ? [el('button', {textContent: 'Mostrar mais', onclick: () => {quantasNuvem += 60; desenhar()}})] : []),
    el('p', {className: 'fraco', textContent: 'Só leio a nuvem: nada lá é apagado nem mudado. Traga só imagens de quem autorizou.'}), el('button', {textContent: 'Procurar novidades', onclick: () => olharNuvem(true)}),
    ...(daNuvem.size ? [barraDaMidia(plural(daNuvem.size, 'marcada', 'marcadas'), el('button', {className: 'principal', disabled: !!ocupada, textContent: ocupada ? 'Espere a leva anterior' : 'Trazer para "' + trabalho.nome + '"', onclick: trazer}), el('button', {textContent: 'Desmarcar', onclick: () => {daNuvem = new Set(); desenhar()}}))] : [])];
}
