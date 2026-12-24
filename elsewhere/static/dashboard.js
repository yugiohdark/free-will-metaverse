/* Public observatory: GET-only, no remote resources, no persistent token storage. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const text = (id, value) => { $(id).textContent = String(value); };
  const num = value => Number.isFinite(Number(value)) ? Math.max(0, Number(value)) : 0;
  const integer = value => Math.round(num(value)).toLocaleString();
  const money = value => '$' + num(value).toFixed(4);
  const slug = value => typeof value === 'string' && /^[A-Za-z0-9_-]+$/.test(value);
  let readToken = '', generation = 0, polling = false, selected = '', snapshot = null, status = null;
  let ready = false;

  async function get(path, token) {
    const response = await fetch(path, {
      method: 'GET', credentials: 'omit', cache: 'no-store', redirect: 'error',
      headers: token ? {Authorization: 'Bearer ' + token} : {}, signal: AbortSignal.timeout(8000)
    });
    if (!response.ok) throw new Error(response.status === 401 || response.status === 403 ? 'auth' : 'unavailable');
    return response.json();
  }

  function renderStatus(data) {
    const worlds = (Array.isArray(data.worlds) ? data.worlds : []).filter(w => slug(w.id));
    if (!worlds.some(w => w.id === selected)) selected = worlds[0]?.id || '';
    $('world').replaceChildren(...worlds.map(w => {
      const option = document.createElement('option'); option.value = w.id;
      option.textContent = String(w.name || w.id).slice(0, 100); option.selected = w.id === selected;
      return option;
    }));
    text('world-name', worlds.find(w => w.id === selected)?.name || selected || 'No world selected');
    text('mode', data.mode === 'demo' ? 'DEMO / FIXTURE' : 'BEDROCK');
    text('demo-note', data.mode === 'demo' ? 'Offline demo · zero-charge fixture' : 'Metered model usage · daily hard caps');
    const budget = data.budget || {};
    text('budget-day', String(budget.day || 'UTC').slice(0, 20));
    text('tokens', `${integer(budget.tokens_used)} / ${integer(budget.daily_tokens)}`);
    text('token-reserved', `${integer(budget.tokens_reserved)} reserved · used + reserved shown`);
    text('spend', `${money(budget.usd_used)} / ${money(budget.daily_usd)}`);
    text('spend-reserved', `${money(budget.usd_reserved)} reserved`);
    $('token-bar').value = Math.min(1, (num(budget.tokens_used) + num(budget.tokens_reserved)) / (num(budget.daily_tokens) || 1));
    $('spend-bar').value = Math.min(1, (num(budget.usd_used) + num(budget.usd_reserved)) / (num(budget.daily_usd) || 1));
    const agents = (Array.isArray(data.agents) ? data.agents : []).filter(a => a.world_id === selected);
    text('agent-count', agents.length);
    $('agents').replaceChildren(...agents.slice(0, 100).map(a => {
      const el = document.createElement('span'); el.className = 'agent'; el.textContent = String(a.id).slice(0, 80); return el;
    }));
    // Explicit field allowlist; never dump JSON, memory, provider payloads or errors.
    const events = (Array.isArray(data.events) ? data.events : []).slice().sort((a,b) => num(b.seq)-num(a.seq)).slice(0, 20);
    $('events').replaceChildren(...events.map(event => {
      const item = document.createElement('li');
      const when = document.createElement('time');
      const date = new Date(event.created_at);
      when.textContent = Number.isNaN(date.getTime()) ? '—' : date.toLocaleTimeString([], {hour:'2-digit',minute:'2-digit',hour12:false});
      const agent = document.createElement('span'); agent.className = 'event-agent'; agent.textContent = String(event.agent_id || 'system').slice(0, 80);
      const caption = document.createElement('span'); caption.className = 'event-summary'; caption.textContent = String(event.summary || event.kind || 'World updated').slice(0, 300);
      item.append(when, agent, caption); return item;
    }));
    if (!events.length) { const empty = document.createElement('li'); empty.className = 'muted'; empty.textContent = 'No public actions yet.'; $('events').append(empty); }
  }

  async function poll() {
    if (polling) return;
    polling = true;
    const epoch = generation, token = readToken;
    try {
      const data = await get('/v1/status', token);
      if (epoch !== generation) return;
      status = data; renderStatus(data);
      const world = selected;
      const next = world ? await get('/v1/worlds/' + encodeURIComponent(world) + '/snapshot', token) : null;
      if (epoch !== generation || world !== selected) return;
      snapshot = next;
      text('revision', 'Revision ' + (next ? integer(next.revision) : '—'));
      text('part-count', integer(next?.parts?.length) + ' parts');
      text('empty', next?.parts?.length ? '' : 'An open world, waiting for its first idea.');
      text('connection', data.paused ? 'Paused · connected' : 'Connected'); $('connection').classList.remove('offline');
      text('updated', 'Updated ' + new Date().toLocaleTimeString() + ' · read-only · 2s refresh');
      $('error').hidden = true;
      ready = true; draw();
    } catch (error) {
      if (epoch !== generation) return;
      ready = false;
      text('connection', 'Disconnected'); $('connection').classList.add('offline');
      text('error', error.message === 'auth' ? 'Read access required. Enter your token under Read access.' : 'Public snapshot unavailable. Showing the last received state; retrying automatically.');
      $('error').hidden = false;
      if (error.message === 'auth') $('access').open = true;
    } finally {
      polling = false;
      if (epoch !== generation) void poll();
    }
  }

  function setReadToken(value) {
    readToken = typeof value === 'string' ? value.trim().slice(0, 4096) : '';
    $('read-token').value = ''; // Never leave a secret in the DOM or screenshot.
    $('access').open = false;
    ready = false; generation++; void poll();
  }
  Object.defineProperty(window, 'elsewhereDashboard', {value: Object.freeze({setReadToken, get ready() { return ready; }})});
  $('auth-form').addEventListener('submit', event => { event.preventDefault(); setReadToken($('read-token').value); });
  $('forget-token').addEventListener('click', () => {
    snapshot = null; status = null; selected = '';
    $('events').replaceChildren(); $('agents').replaceChildren(); draw(); setReadToken('');
  });
  $('world').addEventListener('change', () => { selected = $('world').value; generation++; ready = false; snapshot = null; draw(); void poll(); });

  // Painter's-order axonometric block schematic, deliberately not a Roblox renderer.
  function draw() {
    const canvas = $('world-canvas'), rect = canvas.getBoundingClientRect();
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    canvas.width = Math.round(rect.width*dpr); canvas.height = Math.round(rect.height*dpr);
    const ctx = canvas.getContext('2d'); if (!ctx) return;
    ctx.scale(dpr,dpr);
    const w=rect.width, h=rect.height;
    const parts=(snapshot?.parts || []).slice(0,2000).filter(p =>
      [p.position,p.size,p.color].every(v => Array.isArray(v) && v.length===3 && v.every(Number.isFinite)) && p.size.every(v => v>0));
    let loX=-12, hiX=12, loZ=-12, hiZ=12, topY=10, bottomY=0;
    for(const p of parts){loX=Math.min(loX,p.position[0]-p.size[0]/2);hiX=Math.max(hiX,p.position[0]+p.size[0]/2);loZ=Math.min(loZ,p.position[2]-p.size[2]/2);hiZ=Math.max(hiZ,p.position[2]+p.size[2]/2);topY=Math.max(topY,p.position[1]+p.size[1]/2);bottomY=Math.min(bottomY,p.position[1]-p.size[1]/2);}
    const cx=(loX+hiX)/2, cz=(loZ+hiZ)/2;
    const range=hiX-loX+hiZ-loZ;
    const scale=Math.max(.01,Math.min((w-70)/(range*.866),(h-125)/(range*.5+topY-bottomY)));
    const groundY=h-58-(range*.25)*scale;
    const project=(x,y,z)=>[w/2+((x-cx)-(z-cz))*.866*scale,groundY+((x-cx)+(z-cz))*.5*scale-(y-bottomY)*scale];
    function polygon(points,fill,stroke='#ffffff15') {ctx.beginPath();points.forEach((p,i)=>i?ctx.lineTo(...p):ctx.moveTo(...p));ctx.closePath();ctx.fillStyle=fill;ctx.fill();ctx.strokeStyle=stroke;ctx.lineWidth=.7;ctx.stroke();}
    polygon([project(loX,bottomY,loZ),project(hiX,bottomY,loZ),project(hiX,bottomY,hiZ),project(loX,bottomY,hiZ)],'#385752','#67908266');
    ctx.strokeStyle='#96baaa20';ctx.lineWidth=.6;
    for(let i=0;i<=12;i++){let x=loX+(hiX-loX)*i/12,z=loZ+(hiZ-loZ)*i/12;ctx.beginPath();ctx.moveTo(...project(x,bottomY,loZ));ctx.lineTo(...project(x,bottomY,hiZ));ctx.moveTo(...project(loX,bottomY,z));ctx.lineTo(...project(hiX,bottomY,z));ctx.stroke();}
    parts.sort((a,b)=>(a.position[0]+a.position[2]+a.position[1]*.1)-(b.position[0]+b.position[2]+b.position[1]*.1));
    for(const p of parts){
      const [x,y,z]=p.position, [sx,sy,sz]=p.size.map(v=>v/2);
      const color=f=>'rgb('+p.color.map(c=>Math.round(Math.min(255,Math.max(0,c*f)))).join(',')+')';
      if(p.shape==='Ball'){
        const center=project(x,y,z), radius=Math.max(2,Math.max(sx,sy,sz)*scale);
        const gradient=ctx.createRadialGradient(center[0]-radius*.3,center[1]-radius*.4,0,...center,radius);
        gradient.addColorStop(0,color(1.2));gradient.addColorStop(1,color(.62));ctx.fillStyle=gradient;ctx.beginPath();ctx.ellipse(...center,radius,radius,0,0,Math.PI*2);ctx.fill();
      } else {
        // Cylinders/materials intentionally approximated; all views are schematic.
        polygon([project(x-sx,y-sy,z+sz),project(x+sx,y-sy,z+sz),project(x+sx,y+sy,z+sz),project(x-sx,y+sy,z+sz)],color(.72));
        polygon([project(x+sx,y-sy,z-sz),project(x+sx,y-sy,z+sz),project(x+sx,y+sy,z+sz),project(x+sx,y+sy,z-sz)],color(.88));
        polygon([project(x-sx,y+sy,z-sz),project(x+sx,y+sy,z-sz),project(x+sx,y+sy,z+sz),project(x-sx,y+sy,z+sz)],color(1.12));
      }
    }
  }
  new ResizeObserver(draw).observe($('world-canvas'));
  setInterval(poll,2000); void poll();
})();
