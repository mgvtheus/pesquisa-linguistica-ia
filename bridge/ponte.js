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

async function ir(bot, alvoPos, perto = 2, ms = 60000) {
  bot.pathfinder.setGoal(null);
  await comTempo(bot.pathfinder.goto(new goals.GoalNear(alvoPos.x, alvoPos.y, alvoPos.z, perto)), ms, 'ir');
}

async function executar(bot, a) {
  switch (a.tipo) {
    case 'falar':
      bot.chat(String(a.texto).slice(0, 250));
      return 'dito';

    case 'ir_para': {
      const destino = a.alvo ? acharEntidade(bot, a.alvo).position : new Vec3(a.x, a.y, a.z);
      await ir(bot, destino, a.perto ?? 2);
      return estado(bot).posicao;
    }

    case 'explorar': {
      // anda numa direção aleatória (ou dada) por ~N blocos
      const dist = a.distancia ?? 20;
      const ang = a.direcao != null ? { north: 180, east: 90, south: 0, west: 270 }[a.direcao] * Math.PI / 180 : Math.random() * 2 * Math.PI;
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
      let pos;
      if (a.alvo) pos = acharEntidade(bot, a.alvo).position.offset(0, 1.4, 0);
      else if (a.bloco) {
        const b = bot.findBlock({ matching: x => x && x.name === a.bloco, maxDistance: 32 });
        if (!b) throw new Error(`não vejo ${a.bloco}`);
        pos = b.position.offset(0.5, 0.5, 0.5);
      } else pos = new Vec3(a.x, a.y, a.z);
      await bot.lookAt(pos, true);
      if (a.tipo === 'apontar') { bot.swingArm('right'); await bot.waitForTicks(6); bot.swingArm('right'); }
      return 'ok';
    }

    case 'gesto': {
      const t = a.gesto || 'pular';
      if (t === 'pular') { bot.setControlState('jump', true); await bot.waitForTicks(8); bot.setControlState('jump', false); }
      else if (t === 'agachar') { for (let i = 0; i < 3; i++) { bot.setControlState('sneak', true); await bot.waitForTicks(4); bot.setControlState('sneak', false); await bot.waitForTicks(4); } }
      else if (t === 'acenar') { for (let i = 0; i < 4; i++) { bot.swingArm('right'); await bot.waitForTicks(4); } }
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
      await comTempo(bot.collectBlock.collect(alvos, { ignoreNoPath: true }), 120000, 'coletar');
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
      await bot.toss(item.type, null, Math.min(a.quantidade ?? 1, item.count));
      // Se quem recebe é um agente, ele vai até o item (humanos pegam andando por cima).
      const receptor = bots.get(a.alvo);
      if (receptor) {
        await bot.waitForTicks(15);
        const solto = receptor.nearestEntity(x => x.name === 'item' && x.position.distanceTo(receptor.entity.position) < 8);
        if (solto) await ir(receptor, solto.position, 0.5, 8000).catch(() => {});
      }
      return `dei ${a.item} para ${a.alvo}`;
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
      // Aceita nomes genéricos: "planks" vira <madeira que eu tenho>_planks, etc.
      let nome = a.item;
      if (!bot.registry.itemsByName[nome] || ['planks', 'oak_planks', 'log', 'wood'].includes(nome)) {
        const madeira = bot.inventory.items().map(i => i.name).find(n => n.endsWith('_log'));
        if (madeira && /planks|wood/.test(nome)) nome = madeira.replace('_log', '_planks');
        else if (bot.registry.itemsByName['oak_' + nome]) nome = 'oak_' + nome;
      }
      const item = bot.registry.itemsByName[nome];
      if (!item) throw new Error(`item desconhecido ${a.item}`);
      const mesa = bot.findBlock({ matching: bot.registry.blocksByName.crafting_table.id, maxDistance: 32 });
      let receitas = bot.recipesFor(item.id, null, 1, null);
      let usarMesa = null;
      if (!receitas.length && mesa) { receitas = bot.recipesFor(item.id, null, 1, mesa); usarMesa = mesa; }
      if (!receitas.length) throw new Error(`não posso fazer ${nome} agora (faltam materiais${mesa ? '' : ' ou uma crafting_table por perto'})`);
      if (usarMesa) await ir(bot, usarMesa.position, 2, 30000);
      await bot.craft(receitas[0], Math.min(a.quantidade ?? 1, 16), usarMesa);
      return `fiz ${nome}`;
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

function criarBot(p) {
  return new Promise((resolve, reject) => {
    if (bots.has(p.agente)) return resolve('já existe');
    const bot = mineflayer.createBot({
      host: p.host || 'localhost',
      port: p.porta || 25565,
      username: p.agente,
      version: p.versao || false,
      auth: 'offline',
      hideErrors: false,
    });
    bot.loadPlugin(pathfinder);
    bot.loadPlugin(collectBlock);
    let pronto = false;

    bot.once('spawn', () => {
      const mov = new Movements(bot);
      mov.canDig = true;
      mov.allow1by1towers = true;
      bot.pathfinder.setMovements(mov);
      bots.set(p.agente, bot);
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
    bot.on('playerCollect', (coletor, item) => {
      if (coletor === bot.entity) emitir({ evento: 'pegou_item', agente: p.agente, t: Date.now() });
    });
    bot.on('kicked', motivo => emitir({ evento: 'expulso', agente: p.agente, motivo: String(motivo) }));
    bot.on('end', () => { bots.delete(p.agente); emitir({ evento: 'desconectado', agente: p.agente }); });
    bot.on('error', err => { if (!pronto) reject(err); else emitir({ evento: 'erro', agente: p.agente, erro: String(err) }); });
  });
}

// ---------------- servidor WS ----------------

const wss = new WebSocketServer({ host: '127.0.0.1', port: PORTA_WS });
wss.on('connection', ws => {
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
      if (msg.cmd === 'remover') { bot.quit(); bots.delete(msg.agente); return responder(true, 'removido'); }
      throw new Error(`comando desconhecido ${msg.cmd}`);
    } catch (e) {
      responder(false, e);
    }
  });
});
console.log(`ponte ouvindo em ws://127.0.0.1:${PORTA_WS}`);
