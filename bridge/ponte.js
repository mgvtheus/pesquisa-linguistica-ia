// Ponte: servidor WebSocket que cria e controla bots Mineflayer.
// O orquestrador Python manda comandos; a ponte devolve resultados e eventos.
//
// Protocolo (JSON por mensagem):
//   pedido:   {"id": 1, "cmd": "criar", "agente": "a1", "host": "localhost", "porta": 25565, "versao": "1.21.11"}
//             {"id": 2, "cmd": "acao", "agente": "a1", "acao": {"tipo": "ir_para", "x": 0, "y": 64, "z": 0}}
//             {"id": 3, "cmd": "estado", "agente": "a1"}
//             {"id": 4, "cmd": "remover", "agente": "a1"}
//   resposta: {"id": 1, "ok": true, "resultado": ...} | {"id": 1, "ok": false, "erro": "..."}
//   evento:   {"evento": "chat", "agente": "a1", "de": "b2", "texto": "...", "distancia": 7.2}

const { WebSocketServer } = require('ws');
const mineflayer = require('mineflayer');
const { pathfinder, Movements, goals } = require('mineflayer-pathfinder');
const collectBlock = require('mineflayer-collectblock').plugin;
const { Vec3 } = require('vec3');

const PORTA_WS = Number(process.env.PONTE_PORTA || 8765);
const bots = new Map(); // agente -> bot
let socket = null;

function emitir(evento) {
  if (socket && socket.readyState === 1) socket.send(JSON.stringify(evento));
}

function comTempo(promessa, ms, nome) {
  let t;
  return Promise.race([
    promessa.finally(() => clearTimeout(t)),
    new Promise((_, rej) => { t = setTimeout(() => rej(new Error(`tempo esgotado em ${nome}`)), ms); }),
  ]);
}

// ---------------- percepção ----------------

const BLOCOS_NOTAVEIS = [
  'log', 'stone', 'coal_ore', 'iron_ore', 'copper_ore', 'water', 'lava', 'sand', 'clay',
  'crafting_table', 'furnace', 'chest', 'wheat', 'carrots', 'potatoes', 'sweet_berry_bush',
  'bed', 'farmland', 'grass_block', 'dirt', 'gravel', 'flower', 'pumpkin', 'melon', 'sugar_cane',
];

function direcao(de, para) {
  const dx = para.x - de.x, dz = para.z - de.z;
  const ang = (Math.atan2(dx, -dz) * 180 / Math.PI + 360) % 360; // 0 = norte (-z)
  const nomes = ['north', 'northeast', 'east', 'southeast', 'south', 'southwest', 'west', 'northwest'];
  return nomes[Math.round(ang / 45) % 8];
}

function estado(bot) {
  const pos = bot.entity.position;
  const entidades = Object.values(bot.entities)
    .filter(e => e !== bot.entity && e.position && e.position.distanceTo(pos) < 32)
    .map(e => ({
      tipo: e.type,
      nome: e.type === 'player' ? e.username : (e.name || e.displayName),
      item: e.name === 'item' && e.getDroppedItem ? (e.getDroppedItem() || {}).name : undefined,
      distancia: Number(e.position.distanceTo(pos).toFixed(1)),
      direcao: direcao(pos, e.position),
      segurando: e.heldItem ? e.heldItem.name : undefined,
    }))
    .sort((a, b) => a.distancia - b.distancia)
    .slice(0, 15);

  const blocos = {};
  const vistos = bot.findBlocks({
    matching: b => b && BLOCOS_NOTAVEIS.some(n => b.name.includes(n)) && !['grass_block', 'dirt'].includes(b.name),
    maxDistance: 16,
    count: 200,
  });
  for (const p of vistos) {
    const b = bot.blockAt(p);
    if (!b) continue;
    const d = p.distanceTo(pos);
    if (!blocos[b.name] || blocos[b.name].distancia > d) {
      blocos[b.name] = { distancia: Number(d.toFixed(1)), direcao: direcao(pos, p), x: p.x, y: p.y, z: p.z };
    }
  }

  const placas = bot.findBlocks({ matching: b => b && b.name.includes('sign'), maxDistance: 16, count: 10 })
    .map(p => {
      const b = bot.blockAt(p);
      let texto = '';
      try { texto = (b.getSignText ? b.getSignText()[0] : (b.signText || '')).replace(/\n/g, ' ').trim(); } catch { }
      return { texto, distancia: Number(p.distanceTo(pos).toFixed(1)), direcao: direcao(pos, p), x: p.x, y: p.y, z: p.z };
    })
    .filter(p => p.texto);

  return {
    placas,
    posicao: { x: Math.round(pos.x), y: Math.round(pos.y), z: Math.round(pos.z) },
    vida: bot.health,
    fome: bot.food,
    hora: bot.time.timeOfDay,
    dia: bot.time.isDay,
    chovendo: bot.isRaining,
    segurando: bot.heldItem ? bot.heldItem.name : null,
    inventario: bot.inventory.items().map(i => ({ item: i.name, qtd: i.count })),
    entidades,
    blocos,
  };
}

// ---------------- ações ----------------

function acharItem(bot, nome) {
  // exato; senão parcial ("planks" acha spruce_planks, "log" acha oak_log)
  const itens = bot.inventory.items();
  return itens.find(i => i.name === nome) || itens.find(i => i.name.endsWith('_' + nome) || i.name.includes(String(nome)));
}

function acharJogador(bot, nome) {
  const p = bot.players[nome];
  if (!p || !p.entity) throw new Error(`não vejo ${nome}`);
  return p.entity;
}

function acharEntidade(bot, alvo) {
  if (bot.players[alvo] && bot.players[alvo].entity) return bot.players[alvo].entity;
  const e = bot.nearestEntity(x => x !== bot.entity && (x.name === alvo || x.displayName === alvo));
  if (!e) throw new Error(`não vejo ${alvo}`);
  return e;
}

function finito(v) { return v && [v.x, v.y, v.z].every(Number.isFinite); }

// Resolve o alvo de uma ação: jogador/mob ("alvo"), bloco ("bloco") ou coordenadas.
function posicaoAlvo(bot, a) {
  if (a.alvo) return acharEntidade(bot, a.alvo).position;
  if (a.bloco) {
    const b = bot.findBlock({ matching: x => x && (x.name === a.bloco || (a.bloco === 'log' && x.name.endsWith('_log'))), maxDistance: 48 });
    if (!b) throw new Error(`não vejo ${a.bloco}`);
    return b.position;
  }
  const v = new Vec3(Number(a.x), Number(a.y), Number(a.z));
  if (!finito(v)) throw new Error('faltou dizer para onde (alvo, bloco ou x/y/z)');
  return v;
}

async function ir(bot, alvoPos, perto = 2, ms = 60000) {
  if (!finito(alvoPos)) throw new Error('destino inválido');
  bot.pathfinder.setGoal(null);
  await comTempo(bot.pathfinder.goto(new goals.GoalNear(alvoPos.x, alvoPos.y, alvoPos.z, perto)), ms, 'ir');
}

async function executar(bot, a) {
  switch (a.tipo) {
    case 'falar':
      bot.chat(String(a.texto).slice(0, 250));
      return 'dito';

    case 'ir_para': {
      await ir(bot, posicaoAlvo(bot, a), a.perto ?? 2);
      return estado(bot).posicao;
    }

    case 'explorar': {
      // anda numa direção aleatória (ou dada) por ~N blocos
      const dist = Math.min(Math.max(Number(a.distancia) || 20, 4), 40);
      const graus = { north: 180, northeast: 135, east: 90, southeast: 45, south: 0, southwest: 315, west: 270, northwest: 225 }[String(a.direcao).toLowerCase()];
      const ang = graus != null ? graus * Math.PI / 180 : Math.random() * 2 * Math.PI;
      const p = bot.entity.position;
      const alvo = new Vec3(p.x + Math.sin(ang) * dist, p.y, p.z + Math.cos(ang) * dist);
      bot.pathfinder.setGoal(null);
      await comTempo(bot.pathfinder.goto(new goals.GoalNearXZ(alvo.x, alvo.z, 3)), 45000, 'explorar').catch(() => {});
      return estado(bot).posicao;
    }

    case 'seguir': {
      const e = acharEntidade(bot, a.alvo);
      bot.pathfinder.setGoal(new goals.GoalFollow(e, 2), true);
      return `seguindo ${a.alvo}`;
    }

    case 'olhar':
    case 'apontar': {
      let pos = posicaoAlvo(bot, a);
      pos = a.alvo ? pos.offset(0, 1.4, 0) : pos.offset(0.5, 0.5, 0.5);
      await bot.lookAt(pos, true);
      if (a.tipo === 'apontar') { bot.swingArm('right'); await bot.waitForTicks(6); bot.swingArm('right'); }
      return 'ok';
    }

    case 'gesto': {
      const t = a.gesto || 'pular';
      if (t === 'pular') { bot.setControlState('jump', true); await bot.waitForTicks(8); bot.setControlState('jump', false); }
      else if (t === 'agachar') { for (let i = 0; i < 3; i++) { bot.setControlState('sneak', true); await bot.waitForTicks(4); bot.setControlState('sneak', false); await bot.waitForTicks(4); } }
      else if (t === 'acenar') { for (let i = 0; i < 4; i++) { bot.swingArm('right'); await bot.waitForTicks(4); } }
      else if (t === 'acenar_cabeça') { const y = bot.entity.yaw; for (const d of [0.6, -0.3, 0.6, 0]) { await bot.look(y, d, true); await bot.waitForTicks(3); } }
      else if (t === 'balançar_cabeça') { const y = bot.entity.yaw; for (const d of [0.5, -0.5, 0.5, 0]) { await bot.look(y + d, 0, true); await bot.waitForTicks(3); } }
      return t;
    }

    case 'coletar': {
      const qtd = Math.min(a.quantidade ?? 1, 16);
      const tipos = Object.values(bot.registry.blocksByName).filter(b => b.name === a.bloco || (a.bloco === 'log' && b.name.endsWith('_log')));
      if (!tipos.length) throw new Error(`bloco desconhecido ${a.bloco}`);
      const ids = tipos.map(t => t.id);
      const achados = bot.findBlocks({ matching: ids, maxDistance: 48, count: qtd });
      if (!achados.length) throw new Error(`não há ${a.bloco} por perto`);
      const alvos = achados.map(p => bot.blockAt(p)).filter(Boolean);
      await comTempo(bot.collectBlock.collect(alvos, { ignoreNoPath: true }), 60000, 'coletar').catch(e => { bot.pathfinder.setGoal(null); throw e; });
      return `coletado ${alvos.length} ${a.bloco}`;
    }

    case 'atacar': {
      const e = acharEntidade(bot, a.alvo);
      await ir(bot, e.position, 2, 20000).catch(() => {});
      bot.attack(e);
      return 'golpe';
    }

    case 'dar': {
      const e = acharJogador(bot, a.alvo);
      const item = acharItem(bot, a.item);
      if (!item) throw new Error(`não tenho ${a.item}`);
      await ir(bot, e.position, 3, 30000).catch(() => {});
      await bot.lookAt(e.position.offset(0, 1.2, 0), true);
      const n = Math.min(a.quantidade ?? 1, item.count);
      await bot.toss(item.type, null, n);
      // Se quem recebe é um agente, ele vai até o item (humanos pegam andando por cima).
      const receptor = bots.get(a.alvo);
      if (receptor) {
        await bot.waitForTicks(15);
        const solto = receptor.nearestEntity(x => x.name === 'item' && x.position.distanceTo(receptor.entity.position) < 8);
        if (solto) await ir(receptor, solto.position, 0.5, 8000).catch(() => {});
      }
      return `dei ${n} ${item.name} para ${a.alvo}`;
    }

    case 'largar': {
      const item = acharItem(bot, a.item);
      if (!item) throw new Error(`não tenho ${a.item}`);
      await bot.toss(item.type, null, Math.min(a.quantidade ?? item.count, item.count));
      return 'largado';
    }

    case 'pegar_itens': {
      const itens = Object.values(bot.entities).filter(e => e.name === 'item' && e.position.distanceTo(bot.entity.position) < 16);
      for (const it of itens.slice(0, 5)) await ir(bot, it.position, 0.5, 10000).catch(() => {});
      return `procurei ${itens.length} itens`;
    }

    case 'craftar': {
      // "itens": nomes candidatos (ex.: oak_planks, spruce_planks...); usa o primeiro que der para fazer.
      const candidatos = (a.itens && a.itens.length ? a.itens : [a.item]).filter(n => bot.registry.itemsByName[n]);
      if (!candidatos.length) throw new Error(`item desconhecido ${a.item}`);
      const mesa = bot.findBlock({ matching: bot.registry.blocksByName.crafting_table.id, maxDistance: 32 });
      for (const nome of candidatos) {
        const item = bot.registry.itemsByName[nome];
        let receitas = bot.recipesFor(item.id, null, 1, null);
        let usarMesa = null;
        if (!receitas.length && mesa) { receitas = bot.recipesFor(item.id, null, 1, mesa); usarMesa = mesa; }
        if (!receitas.length) continue;
        if (usarMesa) await ir(bot, usarMesa.position, 2, 30000);
        await bot.craft(receitas[0], Math.min(a.quantidade ?? 1, 16), usarMesa);
        return { feito: nome };
      }
      throw new Error(`não dá para fazer ${a.item} agora (faltam materiais${mesa ? '' : ', ou uma crafting_table por perto'})`);
    }

    case 'colocar': {
      const item = acharItem(bot, a.item);
      if (!item) throw new Error(`não tenho ${a.item}`);
      await bot.equip(item, 'hand');
      const base = bot.entity.position.floored();
      for (const [dx, dz] of [[1, 0], [-1, 0], [0, 1], [0, -1], [1, 1], [-1, -1]]) {
        const ref = bot.blockAt(base.offset(dx, -1, dz));
        const acima = bot.blockAt(base.offset(dx, 0, dz));
        if (ref && ref.boundingBox === 'block' && acima && acima.name === 'air') {
          await bot.placeBlock(ref, new Vec3(0, 1, 0));
          return `coloquei ${a.item}`;
        }
      }
      throw new Error('sem lugar para colocar');
    }

    case 'escrever_placa': {
      // Coloca uma placa no chão e escreve nela (texto já vem em glifos inventados).
      const placa = bot.inventory.items().find(i => i.name.endsWith('_sign') && !i.name.includes('hanging'));
      if (!placa) throw new Error('não tenho placa (sign)');
      await bot.equip(placa, 'hand');
      const base = bot.entity.position.floored();
      for (const [dx, dz] of [[1, 0], [-1, 0], [0, 1], [0, -1], [1, 1], [-1, 1], [1, -1], [-1, -1]]) {
        const ref = bot.blockAt(base.offset(dx, -1, dz));
        const acima = bot.blockAt(base.offset(dx, 0, dz));
        if (ref && ref.boundingBox === 'block' && acima && acima.name === 'air') {
          await bot.placeBlock(ref, new Vec3(0, 1, 0)).catch(() => {});
          await bot.waitForTicks(5);
          const b = bot.blockAt(base.offset(dx, 0, dz));
          if (!b || !b.name.includes('sign')) continue;
          const linhas = [];
          const t = [...String(a.texto)];
          for (let i = 0; i < 4 && i * 12 < t.length; i++) linhas.push(t.slice(i * 12, i * 12 + 12).join(''));
          bot.updateSign(b, linhas.join('\n'));
          await bot.waitForTicks(5);
          return `escrevi numa placa em ${b.position}`;
        }
      }
      throw new Error('sem lugar para a placa');
    }

    case 'comer': {
      const comida = bot.inventory.items().find(i => (a.item ? i.name === a.item : bot.registry.foodsByName[i.name]));
      if (!comida) throw new Error('não tenho comida');
      await bot.equip(comida, 'hand');
      await comTempo(bot.consume(), 10000, 'comer');
      return `comi ${comida.name}`;
    }

    case 'equipar': {
      const item = acharItem(bot, a.item);
      if (!item) throw new Error(`não tenho ${a.item}`);
      await bot.equip(item, 'hand');
      return 'ok';
    }

    case 'craftaveis': {
      // Itens que dá para fabricar AGORA com o inventário (e mesa de trabalho próxima).
      const mesa = bot.findBlock({ matching: bot.registry.blocksByName.crafting_table.id, maxDistance: 6 });
      const out = [];
      for (const id of Object.keys(bot.registry.recipes || {})) {
        const it = bot.registry.items[id];
        if (!it) continue;
        if (bot.recipesFor(it.id, null, 1, null).length || (mesa && bot.recipesFor(it.id, null, 1, mesa).length)) out.push(it.name);
      }
      return out;
    }

    case 'parar':
      bot.pathfinder.setGoal(null);
      bot.clearControlStates();
      return 'parado';

    case 'esperar':
      await bot.waitForTicks(Math.min((a.segundos ?? 3) * 20, 400));
      return 'ok';

    default:
      throw new Error(`ação desconhecida: ${a.tipo}`);
  }
}

// ---------------- bots ----------------

// Instintos: reflexos automáticos de qualquer corpo vivo, sem passar pela IA.
// (nadar para a superfície, comer com fome, revidar ataques, fugir de creeper)
const HOSTIS = new Set(['zombie', 'husk', 'drowned', 'skeleton', 'stray', 'spider', 'cave_spider', 'creeper',
  'witch', 'slime', 'phantom', 'zombie_villager', 'pillager', 'enderman', 'silverfish', 'bogged']);

function instintos(bot, agente) {
  let comendo = false, ultimoGolpe = 0, ultimoAviso = 0;
  bot.on('physicsTick', () => {
    // nadar: na água, segura "pular" para subir e respirar
    const naAgua = bot.entity.isInWater || (bot.oxygenLevel !== undefined && bot.oxygenLevel < 20);
    if (naAgua) bot.setControlState('jump', true);
    else if (bot._nadando) bot.setControlState('jump', false);
    bot._nadando = naAgua;
  });
  const timer = setInterval(async () => {
    if (!bot.entity) return;
    // comer quando estiver com fome
    if (!comendo && bot.food <= 14) {
      const comida = bot.inventory.items().find(i => bot.registry.foodsByName[i.name] && !['rotten_flesh', 'spider_eye', 'poisonous_potato', 'pufferfish'].includes(i.name));
      if (comida) {
        comendo = true;
        try { await bot.equip(comida, 'hand'); await comTempo(bot.consume(), 5000, 'comer'); } catch { }
        comendo = false;
      }
    }
    // perigo por perto
    const mob = bot.nearestEntity(e => e.type === 'hostile' || HOSTIS.has(e.name));
    if (!mob) return;
    const d = mob.position.distanceTo(bot.entity.position);
    if (mob.name === 'creeper' && d < 7) {
      const longe = bot.entity.position.plus(bot.entity.position.minus(mob.position).normalize().scaled(10));
      bot.pathfinder.setGoal(new goals.GoalNearXZ(longe.x, longe.z, 2));
    } else if (d < 3.5 && Date.now() - ultimoGolpe > 650) {
      ultimoGolpe = Date.now();
      try { await bot.lookAt(mob.position.offset(0, mob.height * 0.8, 0), true); bot.attack(mob); } catch { }
    }
    if (d < 10 && Date.now() - ultimoAviso > 15000) {
      ultimoAviso = Date.now();
      emitir({ evento: 'perigo', agente, mob: mob.name, distancia: Number(d.toFixed(1)), t: Date.now() });
    }
  }, 500);
  bot.once('end', () => clearInterval(timer));
}

const params = new Map();   // agente -> parâmetros de conexão (para reconectar)
const removidos = new Set();

function criarBot(p) {
  params.set(p.agente, p);
  removidos.delete(p.agente);
  return new Promise((resolve, reject) => {
    if (bots.has(p.agente)) return resolve('já existe');
    const bot = mineflayer.createBot({
      host: p.host || 'localhost',
      port: p.porta || 25565,
      username: p.agente,
      version: p.versao || false,
      auth: 'offline',
      hideErrors: false,
      viewDistance: 'tiny',      // só os chunks em volta: economiza muita memória com vários bots
      checkTimeoutInterval: 60000,
    });
    bot.loadPlugin(pathfinder);
    bot.loadPlugin(collectBlock);
    let pronto = false;

    bot.once('spawn', () => {
      const mov = new Movements(bot);
      mov.canDig = true;
      mov.allow1by1towers = true;
      mov.allowSprinting = true;
      mov.liquidCost = 6; // evita atravessar água
      bot.pathfinder.setMovements(mov);
      // Sem a ferramenta certa e sem baús, o mineflayer-tool 1.2.0 chama equipForBlock para sempre:
      // trava o Node e enche a memória (ex.: coletar stone sem picareta). Sem buscar em baús, dá só um erro.
      const equipar = bot.tool.equipForBlock.bind(bot.tool);
      bot.tool.equipForBlock = (bloco, op = {}, cb) => equipar(bloco, { ...op, getFromChest: false }, cb);
      // Limites do cálculo de caminho: sem eles, cada bot pode montar uma busca enorme
      // (milhões de nós) e a ponte fica sem memória. Com vários bots, cada um pensa pouco por tick.
      bot.pathfinder.thinkTimeout = 2500;  // ms no total para achar um caminho
      bot.pathfinder.tickTimeout = 8;      // ms por tick (6 bots x 8 ms cabem em um tick de 50 ms)
      bot.pathfinder.searchRadius = 72;    // blocos a partir de onde está
      bots.set(p.agente, bot);
      instintos(bot, p.agente);
      pronto = true;
      resolve('criado');
    });

    bot.on('chat', (de, texto) => {
      if (de === bot.username) return;
      const jog = bot.players[de];
      const dist = jog && jog.entity ? Number(jog.entity.position.distanceTo(bot.entity.position).toFixed(1)) : null;
      emitir({ evento: 'chat', agente: p.agente, de, texto, distancia: dist, t: Date.now() });
    });
    bot.on('death', () => emitir({ evento: 'morte', agente: p.agente, t: Date.now() }));
    bot.on('entityHurt', e => { if (e === bot.entity) emitir({ evento: 'ferido', agente: p.agente, vida: bot.health, t: Date.now() }); });
    bot.on('playerCollect', (coletor) => {
      if (coletor === bot.entity) emitir({ evento: 'pegou_item', agente: p.agente, t: Date.now() });
    });
    bot.on('kicked', motivo => emitir({ evento: 'expulso', agente: p.agente, motivo: typeof motivo === 'string' ? motivo : JSON.stringify(motivo) }));
    bot.on('end', motivo => {
      if (bots.get(p.agente) === bot) bots.delete(p.agente);
      emitir({ evento: 'desconectado', agente: p.agente, motivo: String(motivo) });
      // reconecta sozinho, a não ser que o orquestrador tenha removido o agente
      if (pronto && !removidos.has(p.agente)) {
        setTimeout(() => criarBot(params.get(p.agente))
          .then(() => emitir({ evento: 'reconectado', agente: p.agente }))
          .catch(e => emitir({ evento: 'erro', agente: p.agente, erro: 'reconexão falhou: ' + e })), 5000);
      }
    });
    bot.on('error', err => { if (!pronto) reject(err); else emitir({ evento: 'erro', agente: p.agente, erro: String(err) }); });
  });
}

// ---------------- servidor WS ----------------

const wss = new WebSocketServer({ host: '127.0.0.1', port: PORTA_WS });
wss.on('connection', ws => {
  if (socket && socket.readyState === 1) {
    console.log('já existe um orquestrador conectado; recusando o segundo');
    ws.close(4000, 'já existe um orquestrador conectado');
    return;
  }
  socket = ws;
  console.log('orquestrador conectado');
  ws.on('message', async raw => {
    let msg;
    try { msg = JSON.parse(raw); } catch { return; }
    const responder = (ok, x) => ws.send(JSON.stringify(ok ? { id: msg.id, ok, resultado: x } : { id: msg.id, ok, erro: String(x && x.message || x) }));
    try {
      if (msg.cmd === 'criar') return responder(true, await criarBot(msg));
      if (msg.cmd === 'listar') return responder(true, [...bots.keys()]);
      const bot = bots.get(msg.agente);
      if (!bot) throw new Error(`agente ${msg.agente} não existe`);
      if (msg.cmd === 'estado') return responder(true, estado(bot));
      if (msg.cmd === 'acao') return responder(true, await executar(bot, msg.acao));
      if (msg.cmd === 'remover') { removidos.add(msg.agente); bot.quit(); bots.delete(msg.agente); return responder(true, 'removido'); }
      throw new Error(`comando desconhecido ${msg.cmd}`);
    } catch (e) {
      responder(false, e);
    }
  });
});
console.log(`ponte ouvindo em ws://127.0.0.1:${PORTA_WS}`);
process.on('uncaughtException', e => console.error('erro não tratado (continuando):', e));
process.on('unhandledRejection', e => console.error('promessa rejeitada (continuando):', e));
// Válvula de segurança: se a memória subir demais, cancela todos os cálculos de caminho em andamento
// (é o que mais consome) antes que a ponte caia.
setInterval(() => {
  const mb = Math.round(process.memoryUsage().heapUsed / 1e6);
  if (mb > 1200) {
    console.warn(`memória da ponte alta (${mb} MB): cancelando os caminhos em cálculo`);
    for (const b of bots.values()) { try { b.pathfinder.setGoal(null); b.clearControlStates(); } catch { } }
    if (global.gc) global.gc();
  }
}, 5000);
