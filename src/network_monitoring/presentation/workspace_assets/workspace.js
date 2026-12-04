'use strict';
const $ = s => document.querySelector(s);
const el = (tag, text, cls) => { const n=document.createElement(tag); if(text!==undefined)n.textContent=text; if(cls)n.className=cls; return n; };
const button = (text, action) => {const b=el('button',text); b.type='button'; b.addEventListener('click',action); return b;};
const link = (text, href) => {const a=el('a',text);a.href=href;return a;};
const stamp = us => us===null || us===undefined ? 'Not available' : new Date(us/1000).toISOString().replace('T',' ').replace('Z',' UTC');
const ms = value => value===null || value===undefined ? 'Unavailable' : `${value.toFixed(2)} ms`;
const detailMatch=location.pathname.match(/^\/monitoring\/devices\/(\d+)$/);
const detailId=detailMatch?detailMatch[1]:null;
const admin=location.pathname==='/administration';
const syslog=location.pathname==='/syslog';
let identity, snapshot, selected=null, deviceCursor=0, alertCursor=0, nextDevice=null, nextAlert=null;
let revision=0, historyRevision=0, historyState=null, filterTimer, busy=false;
let adminDeviceCursor=0, adminUserCursor=0;
const adminDevicePages=[], adminUserPages=[];
const exactKeys=new Set(['id','device_id','after_id','after_collected_at','next_after_id',
  'next_alert_after_id','snapshot_us','read_at_us','collected_at','latest_applied_at_us','retired_at',
  'received_at','before_received_at','before_id']);
function exactRead(body) {
  return JSON.parse(body,(key,value,token)=>{
    if(typeof value!=='number'||!exactKeys.has(key))return value;
    if(token?.source)return token.source;
    if(Number.isSafeInteger(value))return String(value);
    throw Error('This browser cannot read the observation identifiers or timestamps exactly.');
  });
}
async function api(url, options={}, parse=null) {
  const response=await fetch(url,{credentials:'same-origin',...options});
  options.signal?.throwIfAborted();
  if(response.status===401){location.assign('/auth/login');throw Object.assign(Error('Session expired.'),{status:401});}
  if(response.status===404&&url.startsWith('/syslog-events/'))throw Error('This event is no longer available.');
  if(!response.ok)throw Error(response.status===403?'Access denied.':response.status===409?'Change conflicts with current state.':response.status===404?'Device is no longer available.':`Request unavailable (${response.status}).`);
  if(response.status===204)return null;
  return parse?parse(await response.text()):response.json();
}
async function mutate(url,method,data){const proof=await api('/auth/csrf');return api(url,{method,headers:{'Content-Type':'application/json','X-CSRF-Token':proof.csrf_token},body:JSON.stringify(data)});}
function announce(text){$('#notice').textContent=text;}
function initialFailure(){if(!snapshot){$('#summary').replaceChildren(el('p','Monitoring data unavailable. Use Refresh to retry.','error'));$('#summary').setAttribute('aria-busy','false');}}
function summary(data){
  const host=$('#summary');host.replaceChildren();host.setAttribute('aria-busy','false');
  const values=[['registered',data.total_registered,''],['DOWN',data.distribution.DOWN,'down'],['UP',data.distribution.UP,'up'],['UNKNOWN',data.distribution.UNKNOWN,'unknown']];
  for(const [label,value,cls] of values){const n=el('div',undefined,`stat ${cls}`);n.append(el('strong',String(value),'number'),el('span',label));host.append(n);}
  const rtt=el('p',`${data.rtt_scope==='device'?'This device':'Fleet'} latest successful attempts · mean ${ms(data.latest_successful_rtt_mean_ms)} · ${data.latest_successful_rtt_count} devices`,'muted');host.append(rtt);
  $('#headline').textContent=admin?'Administration.':detailId?'Device observation.':data.distribution.DOWN?`${data.distribution.DOWN} ${data.distribution.DOWN===1?'device is':'devices are'} down.`:'The network at a glance.';
  $('#snapshot').textContent=stamp(data.snapshot_us);
}
function renderAlerts(data){
  $('#alert-count').textContent=`${data.alerts.OPEN} OPEN / ${data.alerts.ACKNOWLEDGED} ACKNOWLEDGED / ${data.alerts.RESOLVED} RESOLVED`;
  const host=$('#alerts');host.replaceChildren();
  if(!data.unresolved_alerts.length)host.append(el('p',alertCursor?'No more unresolved alerts.':'No unresolved alerts.','muted'));
  for(const a of data.unresolved_alerts){const row=el('article',undefined,'alert');const left=el('div');left.append(a.deleted_at===null?link(a.name,`/monitoring/devices/${a.device_id}`):el('strong',`${a.name} · deleted device`),el('p',`${a.status} · opened ${stamp(a.created_at)}`,'down'));row.append(left);
    if(identity.role==='Administrator'&&a.status==='OPEN')row.append(button('Acknowledge',async()=>{try{await mutate(`/alerts/${a.id}/acknowledge`,'POST',{});await load();}catch(e){announce(e.message);}}));host.append(row);}
  nextAlert=data.next_alert_after_id;$('#more-alerts').hidden=nextAlert===null;
}
function clearSelection(message=''){selected=null;historyRevision++;historyState=null;$('#inspector').hidden=true;$('#selection-note').textContent=message;}
function renderLedger(){
  const data=snapshot;const host=$('#ledger');host.replaceChildren();
  $('#count').textContent=`${data.filtered_count} of ${data.total_registered} registered · ${data.devices.length} on this page`;
  if(!data.devices.length){host.append(el('p',data.total_registered?'No devices match this filter. Clear or change the filter.':'No registered devices. Ask an administrator to register devices.'));return;}
  const table=el('table');table.setAttribute('aria-label','Registered devices');const head=el('thead');const hr=el('tr');
  for(const [label,cls] of [['Device',''],['Status',''],['Last attempt',''],['Last success','optional'],['RTT','optional']]){const th=el('th',label,cls);th.scope='col';hr.append(th);}head.append(hr);table.append(head);const body=el('tbody');
  for(const d of data.devices){const row=el('tr',undefined,d.id===selected?'selected':'');row.dataset.deviceId=d.id;
    const name=el('td');const b=button(d.name,()=>selectDevice(d.id,true));b.className='device-button';b.setAttribute('aria-label',`Inspect ${d.name}`);
    b.addEventListener('keydown',event=>{if(event.key==='Enter'&&event.shiftKey&&!event.altKey&&!event.ctrlKey&&!event.metaKey){event.preventDefault();location.assign(`/monitoring/devices/${d.id}`);}});
    name.append(b,el('span',d.ipv4_address,'address'),link('Full details',`/monitoring/devices/${d.id}`));
    const status=el('td');status.append(el('span',d.availability_status,`state ${d.availability_status.toLowerCase()}`),el('p',d.freshness,'muted'));
    const attempt=el('td');attempt.append(el('time',stamp(d.last_attempt_us)),el('p',d.last_outcome||'No attempts','muted'));
    row.append(name,status,attempt,el('td',stamp(d.last_success_us),'optional'),el('td',ms(d.rtt_ms),'optional'));body.append(row);
  }table.append(body);host.append(table);
}
async function load(){
  const own=++revision;busy=true;$('#refresh').disabled=true;
  const params=new URLSearchParams({limit:'50',after_id:String(deviceCursor),alert_after_id:String(alertCursor),q:$('#filter').value});if(detailId)params.set('device_id',detailId);
  try{const data=await api('/monitoring-snapshot?'+params,{},exactRead);if(own!==revision)return;snapshot=data;summary(data);renderAlerts(data);nextDevice=data.next_after_id;$('#next').hidden=nextDevice===null;
    if(selected&&!data.devices.some(d=>d.id===selected))clearSelection('Selection cleared because it is outside these results.');
    renderLedger();announce('');if(detailId){$('#ledger').closest('section').hidden=true;$('.outages').hidden=true;$('#inspector').classList.add('full');if(data.devices.some(d=>d.id===detailId))mountSnmp(detailId,data.snapshot_us);await selectDevice(detailId,true);}else if(selected&&!$('#inspector').hidden)await showInspector(false);
  }catch(e){if(own===revision){initialFailure();announce(`${e.message} ${snapshot?'Retaining the last snapshot; it is not live.':'No monitoring data available.'}`);}}
  finally{if(own===revision){busy=false;$('#refresh').disabled=false;}}
}
async function selectDevice(id,open){selected=id;$('#selection-note').textContent=`Selected ${snapshot.devices.find(d=>d.id===id)?.name||id}`;renderLedger();if(open)await showInspector(true);else document.querySelector(`tr[data-device-id="${id}"]`)?.scrollIntoView({block:'nearest'});}
function closeInspector(){const id=selected;clearSelection('Inspector closed.');renderLedger();const source=document.querySelector(`tr[data-device-id="${id}"] .device-button`);if(source)source.focus();else $('#filter').focus();}
async function showInspector(focus){
  const d=snapshot.devices.find(d=>d.id===selected);if(!d)return;const host=$('#inspector');host.hidden=false;host.replaceChildren();
  const top=el('div',undefined,'inspector-head');top.append(el('span',detailId?'Device detail / ICMP':'Quick inspector / ICMP','eyebrow'));if(!detailId)top.append(button('Close · Esc',closeInspector));host.append(top,el('h3',d.name),el('p',d.ipv4_address,'address'),el('p',d.availability_status,`state ${d.availability_status.toLowerCase()}`),el('p',ms(d.rtt_ms),'metric'));
  const facts=el('dl',undefined,'facts');for(const [label,value] of [['Last attempt',stamp(d.last_attempt_us)],['Last success',stamp(d.last_success_us)],['Latest outcome',d.last_outcome||'No attempts'],['Data freshness',d.freshness],['Stale threshold',d.stale_after_seconds===null?'Unconfigured':`${d.stale_after_seconds} seconds`]])facts.append(el('dt',label),el('dd',value));host.append(facts);
  if(!detailId)host.append(link('Open full device details ↗',`/monitoring/devices/${d.id}`));else host.append(
    link('Back to monitoring','/monitoring'),link('View stored SNMP','#snmp-title'),link('View stored Syslog',syslogHref(d.id)));
  if(identity.role==='Administrator')host.append(link('Manage this device',`/administration?device=${d.id}`));
  const ranges=el('div',undefined,'ranges');for(const hours of [1,6,24]){const b=button(`${hours}h`,()=>loadHistory(d.id,hours));b.dataset.hours=hours;ranges.append(b);}host.append(ranges,el('div',undefined));host.lastChild.id='history';
  await loadHistory(d.id,historyState?.deviceId===d.id?historyState.hours:1);
  if(focus){host.focus({preventScroll:true});if(innerWidth<=1000)host.scrollIntoView({block:'start'});}
}
async function loadHistory(deviceId,hours,cursor=null){
  const own=++historyRevision;const host=$('#history');if(!host)return;
  if(!cursor){historyState={deviceId,hours,from:Math.max(0,snapshot.snapshot_us-hours*3600000000),to:snapshot.snapshot_us,checks:[],cursor:null};host.replaceChildren(el('p','Loading ICMP history…'));}
  const state=historyState;
  document.querySelectorAll('[data-hours]').forEach(b=>b.setAttribute('aria-pressed',String(Number(b.dataset.hours)===hours)));
  const params=new URLSearchParams({from_us:String(state.from),to_us:String(state.to),limit:'100',...(cursor||{})});
  try{const page=await api(`/devices/${deviceId}/icmp-history?${params}`);if(own!==historyRevision||selected!==deviceId)return;state.checks.push(...page.checks);state.cursor=page.next_cursor;drawHistory(host,state);}
  catch(e){if(own===historyRevision)host.replaceChildren(el('p',`${e.message} History unavailable.`,'error'),button('Retry history',()=>loadHistory(deviceId,hours)));}
}
function drawHistory(host,state){
  host.replaceChildren(el('p',`ICMP RTT · ${state.hours}h · ${state.checks.length} checks loaded`));
  host.append(el('p',`${stamp(state.from)} to ${stamp(state.to)}`,'muted'));
  if(!state.checks.length){host.append(el('p','No recorded checks in this time range.'));return;}
  const ns='http://www.w3.org/2000/svg';const svg=document.createElementNS(ns,'svg');svg.setAttribute('viewBox','0 0 500 240');svg.setAttribute('role','img');svg.setAttribute('aria-label',`RTT history for ${snapshot.devices.find(d=>d.id===state.deviceId)?.name}; gaps for failed checks; separate outcome timeline. Text observations follow.`);
  const node=(tag,attrs,text)=>{const n=document.createElementNS(ns,tag);for(const [k,v]of Object.entries(attrs))n.setAttribute(k,String(v));if(text)n.textContent=text;svg.append(n);return n;};
  const max=Math.max(1,...state.checks.map(c=>c.rtt_ms??0));const x=c=>40+440*(c.checked_at-state.from)/Math.max(1,state.to-state.from);const y=c=>150-120*c.rtt_ms/max;
  node('line',{x1:40,x2:480,y1:155,y2:155,class:'axis'});node('text',{x:0,y:24},`${max.toFixed(1)}`);node('text',{x:0,y:154},'0 ms');node('text',{x:40,y:185},'Check outcomes');
  let path='';let pen=false;
  for(const c of state.checks){if(c.outcome==='SUCCESS'){path+=`${pen?' L':' M'}${x(c)} ${y(c)}`;pen=true;node('circle',{cx:x(c),cy:y(c),r:3,class:'point'});}else pen=false;
    const mark=node('rect',{x:x(c)-2,y:200,width:4,height:16,class:c.outcome==='SUCCESS'?'point':c.outcome==='NO_RESPONSE'?'failure':'execution'});const title=document.createElementNS(ns,'title');title.textContent=`${stamp(c.checked_at)} ${c.outcome} ${ms(c.rtt_ms)}`;mark.append(title);}
  node('path',{d:path,class:'plot'});host.append(svg,el('p','Olive: success · Red: no response · Ochre: execution error. Missing RTT breaks the line.','muted'));
  if(state.cursor){host.append(el('p','Partial history. Load the next page to continue; no samples are inferred.','error'),button('Load next 100 checks',()=>loadHistory(state.deviceId,state.hours,state.cursor)));}
  const details=el('details');details.append(el('summary','Text observations'));const list=el('ol',undefined,'history-list');for(const c of state.checks)list.append(el('li',`${stamp(c.checked_at)} · ${c.outcome} · ${ms(c.rtt_ms)}`));details.append(list);host.append(details);
}
const snmpPageSize=25;
const hourUs=3600000000n;
const unavailable='Unavailable';
const snmpAdminStatus=[null,'Up','Down','Testing'];
const snmpOperStatus=[null,'Up','Down','Testing','Unknown','Dormant','Not present','Lower layer down'];
let snmpView;

function storedTime(value){
  if(value==null)return unavailable;
  const micros=BigInt(value);
  const date=new Date(Number(micros/1000n));
  if(!Number.isFinite(date.getTime()))return `${value} µs since Unix epoch`;
  const fraction=String(micros%1000000n).padStart(6,'0');
  return `${date.toISOString().slice(0,-5).replace('T',' ')}.${fraction} UTC`;
}
function snmpOutcome(outcome){
  if(outcome==null)return unavailable;
  const words=outcome.toLowerCase().replaceAll('_',' ');
  return words[0].toUpperCase()+words.slice(1);
}
function storedFacts(entries){
  const facts=el('dl',undefined,'facts');
  for(const [label,value] of entries)facts.append(el('dt',label),el('dd',value??unavailable));
  return facts;
}
function storedTable(label,columns,rows){
  const region=el('div',undefined,'stored-table');
  region.tabIndex=0;
  region.setAttribute('role','region');
  region.setAttribute('aria-label',label);
  const table=el('table');
  const headers=table.createTHead().insertRow();
  for(const column of columns){
    const header=el('th',column);
    header.scope='col';
    headers.append(header);
  }
  const body=table.createTBody();
  for(const values of rows){
    const row=body.insertRow();
    for(const value of values){
      const cell=row.insertCell();
      if(value instanceof Node)cell.append(value);
      else cell.textContent=value??unavailable;
    }
  }
  region.append(table);
  return region;
}
function storedRequest(host,label){
  let controller;
  const stop=()=>controller?.abort();
  const status=(text,style)=>{
    if(host.contains(document.activeElement))host.focus({preventScroll:true});
    const message=el('p',text,style);
    message.setAttribute('role','status');
    host.replaceChildren(message);
  };
  async function load(url,render){
    stop();
    controller=new AbortController();
    const {signal}=controller;
    host.setAttribute('aria-busy','true');
    status(`Loading ${label}…`,'muted');
    try{
      const data=await api(url,{signal},exactRead);
      if(signal.aborted)return;
      render(data,host);
    }catch(error){
      if(signal.aborted)return;
      if(error.status===401){
        status('Session expired.','error');
        host.append(link('Sign in','/auth/login'));
      }else{
        status(`${label[0].toUpperCase()}${label.slice(1)} unavailable. ${error.message}`,'error');
        host.append(button(`Retry ${label}`,()=>load(url,render)));
      }
    }finally{
      if(!signal.aborted)host.setAttribute('aria-busy','false');
    }
  }
  return {load,stop,clear(text){
    stop();
    host.setAttribute('aria-busy','false');
    if(text)status(text,'muted');
    else host.replaceChildren();
  }};
}
function storedPager(host,label,cursor,next,load){
  const nav=el('div',undefined,'pagination');
  if(cursor)nav.append(button(`First ${label} page`,()=>load()));
  if(next)nav.append(button(`Next ${label} page`,()=>load(next)));
  if(nav.childElementCount)host.append(nav);
}
function snmpDescription(item){
  if(item.description==null||item.description==='')return unavailable;
  return item.description_truncated?item.description+'…':item.description;
}
function snmpSampleValues(sample){
  return [storedTime(sample?.collected_at),snmpAdminStatus[sample?.administrative_status],
    snmpOperStatus[sample?.operational_status],sample?.in_octets,sample?.out_octets];
}
const snmpSampleColumns=['Sample time (UTC)','Administrative status','Operational status','In (octets)','Out (octets)'];

function mountSnmp(deviceId,openedAt){
  if(snmpView?.deviceId===deviceId)return;
  snmpView?.stop();
  const root=$('#device-snmp');
  const inventory=storedRequest($('#snmp-inventory'),'SNMP inventory');
  const detail=storedRequest($('#snmp-interface-detail'),'interface detail');
  const samples=storedRequest($('#snmp-samples'),'interface samples');
  const collections=storedRequest($('#snmp-collections'),'collection history');
  const form=$('#snmp-window');
  const title=$('#snmp-interface-title');
  const windowStatus=$('#snmp-window-status');
  const path=`/devices/${deviceId}/snmp`;
  let selectedInterface=null,historyWindow;

  function listUrl(suffix,query,cursor){
    return path+suffix+'?'+new URLSearchParams({limit:String(snmpPageSize),...query,...cursor});
  }
  function markSelection(){
    root.querySelectorAll('[data-snmp-interface]').forEach(control=>{
      control.setAttribute('aria-pressed',String(control.dataset.snmpInterface===selectedInterface?.id));
    });
  }
  function showSamples(item,cursor=null){
    samples.load(listUrl(`/interfaces/${item.id}/history`,historyWindow,cursor),(page,host)=>{
      host.replaceChildren(el('h4','Samples in the selected window'));
      if(page.samples.length)host.append(storedTable('Stored interface samples',snmpSampleColumns,page.samples.map(snmpSampleValues)));
      else host.append(el('p','No stored samples in this window.','muted'));
      storedPager(host,'sample',cursor,page.next_cursor,next=>showSamples(item,next));
    });
  }
  function selectInterface(item){
    selectedInterface=item;
    markSelection();
    title.textContent=`Interface ${item.if_index} samples`;
    detail.load(`${path}/interfaces/${item.id}`,(page,host)=>{
      const saved=page.interface;
      host.replaceChildren(storedFacts([['Interface description',snmpDescription(saved)],
        ['Retired (UTC)',saved.retired_at==null?'Current inventory':storedTime(saved.retired_at)]]),
        el('h4','Latest stored sample'));
      if(saved.latest_sample)host.append(storedTable('Latest stored sample',snmpSampleColumns,[snmpSampleValues(saved.latest_sample)]));
      else host.append(el('p','No stored sample for this interface.','muted'));
    });
    showSamples(item);
  }
  function showInventory(cursor=null){
    inventory.load(listUrl('/interfaces',{},cursor),(page,host)=>{
      const summary=page.snmp;
      const setting=summary.monitoring.snmp_enabled;
      const continuity=summary.inventory_continuity_valid;
      host.replaceChildren(storedFacts([
        ['SNMP configuration',setting==null?unavailable:setting?'Enabled':'Disabled'],
        ['Configured interval (seconds)',summary.monitoring.snmp_interval_seconds],
        ['Latest SNMP collection outcome',snmpOutcome(summary.latest_collection?.outcome)],
        ['Latest SNMP collection (UTC)',storedTime(summary.latest_collection?.collected_at)],
        ['Last successful SNMP collection (UTC)',storedTime(summary.last_successful_collection?.collected_at)],
        ['Latest SNMP result applied (UTC)',storedTime(summary.latest_applied_at_us)],
        ['Inventory continuity',continuity==null?unavailable:continuity?'Valid':'Not valid'],
        ['SNMP inventory read (UTC)',storedTime(page.read_at_us)],
      ]));
      if(summary.clock_skew)host.append(el('p','A stored SNMP timestamp is ahead of the read time.','error'));
      host.append(el('h3','Current interface inventory'),
        el('p','Statuses are samples from the last successful SNMP collection.','muted'));
      if(page.interfaces.length){
        const rows=page.interfaces.map(item=>{
          const control=button(`Inspect interface ${item.if_index}`,()=>selectInterface(item));
          control.dataset.snmpInterface=item.id;
          control.setAttribute('aria-controls','snmp-interface');
          return [control,snmpDescription(item),
            snmpAdminStatus[item.latest_sample?.administrative_status],
            snmpOperStatus[item.latest_sample?.operational_status]];
        });
        host.append(storedTable('Current interface inventory',
          ['Interface index','Description','Administrative status','Operational status'],rows));
        markSelection();
      }else host.append(el('p','No current interfaces in this inventory page.','muted'));
      storedPager(host,'interface',cursor,page.next_cursor,showInventory);
    });
  }
  function showCollections(cursor=null){
    collections.load(listUrl('/collections',historyWindow,cursor),(page,host)=>{
      host.replaceChildren();
      if(page.collections.length)host.append(storedTable('Stored SNMP collection history',
        ['Observation time (UTC)','Collection outcome','Agent uptime (hundredths of a second)'],
        page.collections.map(row=>[storedTime(row.collected_at),snmpOutcome(row.outcome),row.uptime_ticks])));
      else host.append(el('p','No stored collections in this window.','muted'));
      storedPager(host,'collection',cursor,page.next_cursor,showCollections);
    });
  }
  function applyWindow(){
    const endInput=form.elements.end.value;
    const endMs=endInput?Date.parse(endInput+'Z'):null;
    if(endInput&&(!Number.isFinite(endMs)||endMs<0)){
      windowStatus.textContent='Enter a valid UTC end time on or after January 1, 1970.';
      return;
    }
    const end=endInput?BigInt(endMs)*1000n:BigInt(openedAt);
    const start=end-BigInt(form.elements.hours.value)*hourUs;
    historyWindow={from_us:String(start<0n?0n:start),to_us:String(end)};
    windowStatus.textContent=`Samples and collections from ${storedTime(historyWindow.from_us)} to ${storedTime(end)} (inclusive).`;
    if(selectedInterface)showSamples(selectedInterface);
    showCollections();
  }
  function restart(){
    selectedInterface=null;
    title.textContent='Interface samples';
    detail.clear('Select an interface to see its latest sample and stored history.');
    samples.clear('');
    showInventory();
    showCollections();
  }
  snmpView={deviceId,stop(){inventory.stop();detail.stop();samples.stop();collections.stop();}};
  form.reset();
  form.onsubmit=event=>{event.preventDefault();applyWindow();};
  $('#reload-snmp').onclick=restart;
  root.hidden=false;
  // Establish the shared window before loading the inventory so selection can
  // never start a history request with an uninitialized range.
  detail.clear('Select an interface to see its latest sample and stored history.');
  samples.clear('');
  applyWindow();
  showInventory();
}

const syslogSeverities=['Emergency','Alert','Critical','Error','Warning','Notice','Informational','Debug'];
const syslogParseStatus={SUCCESS:'Parsed',FAILED:'Parse failed',UNKNOWN:'Unknown'};
const validStoredId=value=>/^[1-9]\d{0,18}$/.test(value)&&BigInt(value)<=9223372036854775807n;
const syslogHref=id=>`/syslog?device_id=${encodeURIComponent(id)}`;

function syslogField(value,truncated){
  return (value??unavailable)+(truncated?' (truncated)':'');
}
function syslogAssociation(event){
  if(event.device_id==null)return 'Unassociated';
  const device=event.device;
  const id=`Device ID ${event.device_id}`;
  if(!device?.name)return id+(device?.deleted_at==null?'':' (deleted)');
  return `${syslogField(device.name,device.name_truncated)}${device.deleted_at==null?'':' (deleted)'} · ${id}`;
}
function syslogSeverity(value){
  return value==null?unavailable:`${value} ${syslogSeverities[value]}`;
}
function syslogMessage(label,value,truncated){
  const block=el('div',undefined,'syslog-message');
  block.append(el('strong',label+(truncated?' (truncated)':'')),
    el('pre',value===''?'Empty':value??unavailable));
  return block;
}
function showSyslog(){
  const form=$('#syslog-filters');
  const fields=form.elements;
  const scope=new URLSearchParams(location.search).getAll('device_id');
  const scopeId=scope[0]??null;
  const scopeLabel=$('#syslog-scope');
  const error=$('#syslog-filter-error');
  const refresh=$('#refresh-syslog');
  const listHost=$('#syslog-list');
  const list=storedRequest(listHost,'event list');
  const detail=storedRequest($('#syslog-detail'),'event detail');
  let anchor=BigInt(Date.now())*1000n;
  let criteria,selected=null;

  $('#syslog-view').hidden=false;
  document.title='Network journal · Stored Syslog';
  if(scopeId!==null){
    scopeLabel.append(link('All devices and unassociated events','/syslog'));
    if(scope.length!==1||!validStoredId(scopeId)){
      error.textContent='Invalid stored device ID.';
      form.hidden=refresh.hidden=$('#syslog-event').hidden=true;
      return;
    }
    scopeLabel.prepend(document.createTextNode(`Stored association · Device ID ${scopeId}. `));
    $('#syslog-device-control').hidden=$('#syslog-association-control').hidden=true;
  }else scopeLabel.textContent='All devices and unassociated events';

  function markSelection(){
    listHost.querySelectorAll('[data-syslog-event]').forEach(control=>{
      control.setAttribute('aria-pressed',String(control.dataset.syslogEvent===selected));
    });
  }
  function openEvent(event,trigger){
    selected=event.id;
    markSelection();
    $('#syslog-event-title').focus();
    detail.load(`/syslog-events/${event.id}`,(record,host)=>{
      if(record.id!==event.id||record.received_at!==event.received_at||record.device_id!==event.device_id){
        throw Error('This event has changed. Refresh events and select it again.');
      }
      const facts=storedFacts([
        ['Event ID',record.id],
        ['Received (UTC)',storedTime(record.received_at)],
        ['Source address',syslogField(record.source_address,record.source_address_truncated)],
        ['Stored association',syslogAssociation(record)],
        ['Hostname',syslogField(record.hostname,record.hostname_truncated)],
        ['Severity',syslogSeverity(record.severity)],
        ['Facility',record.facility],
        ['Priority (PRI)',record.pri],
        ['Parse status',syslogParseStatus[record.parse_status]],
      ]);
      host.replaceChildren(facts,
        syslogMessage('Parsed message',record.message,record.message_truncated),
        syslogMessage('Stored raw text',record.raw_message,record.raw_message_truncated));
      if(record.raw_bytes_base64!=null){
        const bytes=el('details');
        bytes.append(el('summary','Original bytes (Base64)'),
          el('pre',record.raw_bytes_base64,'syslog-bytes'));
        host.append(bytes);
      }else host.append(el('p','Original bytes unavailable.','muted'));
      host.append(button('Back to selected event',()=>trigger.focus()));
    });
  }
  function showPage(cursor=null){
    selected=null;
    detail.clear('Select an event to see its stored detail.');
    const query=new URLSearchParams({...criteria,limit:'25',...cursor});
    list.load('/syslog-events?'+query,(page,host)=>{
      host.replaceChildren();
      if(!page.events.length){
        const hasFilters=criteria.source_address||criteria.severity||criteria.association||
          criteria.parse_status||(!scopeId&&criteria.device_id);
        const message=hasFilters?'No events match the applied filters in this window.':
          'No stored events in this time window.';
        host.append(el('p',cursor?'No further stored events on this page.':message,'muted'));
      }else{
        const rows=page.events.map(event=>{
          const inspect=button('View event',()=>openEvent(event,inspect));
          inspect.dataset.syslogEvent=event.id;
          inspect.setAttribute('aria-label',`View event ${event.id}`);
          inspect.setAttribute('aria-controls','syslog-event');
          inspect.setAttribute('aria-pressed','false');
          const receipt=el('div');
          receipt.append(el('time',storedTime(event.received_at)),inspect);
          const source=el('div');
          source.append(el('span',syslogField(event.source_address,event.source_address_truncated),'address'));
          const association=syslogAssociation(event);
          if(event.device_id!=null&&!scopeId)source.append(link(association,syslogHref(event.device_id)));
          else source.append(el('span',association));
          const parsed=el('div');
          parsed.append(el('span',syslogSeverity(event.severity)),
            el('p',syslogParseStatus[event.parse_status]??unavailable,'muted'),
            el('span',`Hostname: ${syslogField(event.hostname,event.hostname_truncated)}`));
          const preview=event.message_preview!=null?
            syslogMessage('Parsed preview',event.message_preview,event.message_truncated):
            syslogMessage('Raw preview',event.raw_message_preview,event.raw_message_truncated);
          return [receipt,source,parsed,preview];
        });
        host.append(storedTable('Stored Syslog events',
          ['Received (UTC)','Source and association','Severity and parse status','Message preview'],rows));
      }
      storedPager(host,'event',cursor,page.next_cursor,showPage);
    });
  }
  function applyFilters(advance=false){
    if(!form.reportValidity())return;
    const endInput=fields.end.value;
    const endMs=endInput?Date.parse(endInput+'Z'):null;
    const address=fields.source_address.value.trim();
    const octets=address.split('.');
    const deviceId=scopeId??fields.device_id.value.trim();
    const association=scopeId?'':fields.association.value;
    error.textContent='';
    if(endInput&&(!Number.isFinite(endMs)||endMs<0)){
      error.textContent='Enter a valid UTC end time on or after January 1, 1970.';
    }else if(address&&(octets.length!==4||octets.some(octet=>!(/^(0|[1-9]\d{0,2})$/.test(octet))||Number(octet)>255))){
      error.textContent='Enter a complete IPv4 address without leading zeros.';
    }else if(deviceId&&!validStoredId(deviceId)){
      error.textContent='Enter a valid stored device ID.';
    }else if(deviceId&&association==='unlinked'){
      error.textContent='Remove the device ID or select a different association filter.';
    }
    if(error.textContent)return;

    if(advance&&!endInput)anchor=BigInt(Date.now())*1000n;
    const end=endInput?BigInt(endMs)*1000n:anchor;
    const start=end-BigInt(fields.minutes.value)*60000000n;
    criteria={from_us:String(start<0n?0n:start),to_us:String(end)};
    for(const [key,value] of [['source_address',address],['device_id',deviceId],['association',association],
      ['severity',fields.severity.value],['parse_status',fields.parse_status.value]]){
      if(value)criteria[key]=value;
    }
    $('#syslog-window-status').textContent=`Received from ${storedTime(criteria.from_us)} to ${storedTime(end)} (inclusive).`;
    showPage();
  }

  form.onsubmit=event=>{event.preventDefault();applyFilters();};
  refresh.onclick=()=>applyFilters(true);
  applyFilters();
}

async function loadAdminDevices(){
  try{const page=await api(`/devices?limit=50&after_id=${adminDeviceCursor}`);const host=$('#admin-devices');host.replaceChildren();
    const requested=new URLSearchParams(location.search).get('device');
    if(requested&&/^[1-9]\d*$/.test(requested)&&!page.devices.some(d=>String(d.id)===requested)){
      page.devices.unshift(await api(`/devices/${requested}`));
      host.append(el('p','Requested device shown before this inventory page.','muted'));
    }
    for(const d of page.devices){const form=el('form',undefined,'admin-row');const label=el('label','Name ');const input=el('input');input.value=d.name;input.required=true;input.maxLength=255;label.append(input);const enabled=el('input');enabled.type='checkbox';enabled.checked=d.monitoring_enabled;const admission=el('label','Monitoring enabled ');admission.append(enabled);const save=el('button','Save device');save.type='submit';const result=el('span');result.setAttribute('role','status');form.append(link(`#${d.id} · ${d.ipv4_address}`,`/monitoring/devices/${d.id}`),label,admission,save,result);
      form.addEventListener('submit',async e=>{e.preventDefault();save.disabled=true;try{await mutate(`/devices/${d.id}`,'PATCH',{name:input.value,monitoring_enabled:enabled.checked});result.textContent='Saved.';}catch(err){result.textContent=err.message;}finally{save.disabled=false;}});if(new URLSearchParams(location.search).get('device')===String(d.id))form.classList.add('selected');host.append(form);}
    $('#admin-first').hidden=$('#admin-prev').hidden=adminDevicePages.length===0;
    $('#admin-first').onclick=()=>{adminDevicePages.length=0;adminDeviceCursor=0;loadAdminDevices();};
    $('#admin-prev').onclick=()=>{adminDeviceCursor=adminDevicePages.pop()??0;loadAdminDevices();};
    $('#admin-next').hidden=page.next_after_id===null;$('#admin-next').onclick=()=>{adminDevicePages.push(adminDeviceCursor);adminDeviceCursor=page.next_after_id;loadAdminDevices();};
  }catch(e){$('#admin-devices').textContent=e.message;}
}
async function loadAdminUsers(){try{const page=await api(`/users?limit=50&after_id=${adminUserCursor}`);const host=$('#admin-users');host.replaceChildren();
  for(const u of page.users){const row=el('div',undefined,'admin-row');const role=el('select');role.setAttribute('aria-label',`Role for ${u.username}`);for(const r of ['Viewer','Administrator']){const o=el('option',r);o.value=r;role.append(o);}role.value=u.role;const result=el('span');result.setAttribute('role','status');row.append(el('strong',u.username),el('span',u.enabled?'Enabled':'Disabled'),role,button('Save role',async()=>{try{await mutate(`/users/${u.id}/role`,'PATCH',{role:role.value});result.textContent='Role saved.';}catch(e){result.textContent=e.message;}}));if(u.enabled)row.append(button('Disable account',async()=>{try{await mutate(`/users/${u.id}/disable`,'PATCH',{});await loadAdminUsers();}catch(e){result.textContent=e.message;}}));row.append(result);host.append(row);}
  $('#users-first').hidden=$('#users-prev').hidden=adminUserPages.length===0;
  $('#users-first').onclick=()=>{adminUserPages.length=0;adminUserCursor=0;loadAdminUsers();};
  $('#users-prev').onclick=()=>{adminUserCursor=adminUserPages.pop()??0;loadAdminUsers();};
  $('#users-next').hidden=page.next_after_id===null;$('#users-next').onclick=()=>{adminUserPages.push(adminUserCursor);adminUserCursor=page.next_after_id;loadAdminUsers();};
}catch(e){$('#admin-users').textContent=e.message;}}
$('#filter').addEventListener('input',()=>{clearTimeout(filterTimer);revision++;clearSelection('Selection cleared after filter change.');filterTimer=setTimeout(()=>{deviceCursor=0;load();},200);});
$('#next').onclick=()=>{deviceCursor=nextDevice;clearSelection('Selection cleared after page change.');load();};$('#first').onclick=()=>{deviceCursor=0;clearSelection();load();};
$('#more-alerts').onclick=()=>{alertCursor=nextAlert;load();};$('#refresh').onclick=async()=>{alertCursor=0;if(!identity){location.reload();return;}await Promise.all([load(),...(admin?[loadAdminDevices(),loadAdminUsers()]:[])]);};
$('#help-open').onclick=()=>$('#help').showModal();$('#help-close').onclick=()=>$('#help').close();
$('#logout').onclick=async()=>{try{await mutate('/auth/logout','POST',{});location.assign('/auth/login');}catch(e){announce(e.message);}};
document.addEventListener('keydown',e=>{
  if(e.defaultPrevented||e.isComposing||e.altKey||e.ctrlKey||e.metaKey)return;
  const target=e.target;if(target.closest('input,textarea,select,[contenteditable]:not([contenteditable=false]),[role=textbox],[role=combobox]'))return;
  if(e.key==='Escape'){if($('#help').open)return;if(!$('#inspector').hidden&&!detailId){e.preventDefault();closeInspector();}return;}
  if(!$('#shortcuts').checked||admin||syslog||detailId||$('#help').open||busy)return;
  if(e.key==='?'&&!target.closest('button,a')){e.preventDefault();$('#help').showModal();return;}
  if(target.closest('button,a'))return;
  if(e.key==='/'){e.preventDefault();$('#filter').focus();}
  if((e.key==='j'||e.key==='k')&&!e.shiftKey&&snapshot?.devices.length){e.preventDefault();const i=snapshot.devices.findIndex(d=>d.id===selected);const next=i<0?(e.key==='j'?0:snapshot.devices.length-1):Math.max(0,Math.min(snapshot.devices.length-1,i+(e.key==='j'?1:-1)));const wasOpen=!$('#inspector').hidden;selectDevice(snapshot.devices[next].id,wasOpen);}
  if(e.key==='Enter'&&selected){e.preventDefault();if(e.shiftKey)location.assign(`/monitoring/devices/${selected}`);else showInspector(true);}
});
setInterval(()=>{$('#display').textContent=stamp(Date.now()*1000);if(snapshot){const age=Math.max(0,Date.now()-snapshot.snapshot_us/1000);$('#snapshot').title=`Snapshot age ${Math.floor(age/1000)} seconds`;if(age>60000&&!$('#notice').textContent)announce(`Snapshot is ${Math.floor(age/1000)} seconds old. Refresh to retrieve current data; displayed status is retained.`);}},1000);
(async()=>{try{$('#display').textContent=stamp(Date.now()*1000);identity=await api('/auth/me');$('#identity').textContent=`${identity.username} / ${identity.role}`;$('#admin-link').hidden=identity.role!=='Administrator';$(syslog?'#syslog-link':admin?'#admin-link':'#monitor-link').setAttribute('aria-current','page');
  if(syslog){
    for(const selector of ['#main > .intro','#summary','#monitoring'])$(selector).hidden=true;
    announce('');
    showSyslog();
    return;
  }
  if(admin){$('#workspace-label').textContent='Administration workspace';$('#monitoring').hidden=true;$('#administration').hidden=false;await Promise.all([loadAdminDevices(),loadAdminUsers()]);}await load();}catch(e){initialFailure();announce(e.message);}})();
