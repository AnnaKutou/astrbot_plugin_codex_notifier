const $=s=>document.querySelector(s),all=s=>Array.from(document.querySelectorAll(s))
const bridge=window.AstrBotPluginView, main=$('main'), dialog=$('#dialog')
const tabs=['运行概览','群聊管理','私聊管理','消息模板','推送记录','测试与调试']
const labels={forecast:'重置预测',feed:'事件动态',status:'服务状态'}
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))
const dt=x=>x?new Date(typeof x==='number'?1000*x:x).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false}):'—'
const opt=(v,t,s)=>'<option value="'+esc(v)+'" '+(s===v?'selected':'')+'>'+esc(t)+'</option>'
const pane=(t,b)=>'<section class="pane">'+(t?'<h2>'+esc(t)+'</h2>':'')+b+'</section>'
const empty=t=>'<div class="empty">'+esc(t)+'</div>'
const table=(cols,rows)=>'<div class="scroll"><table><thead><tr>'+cols.map(c=>'<th>'+c+'</th>').join('')+'</tr></thead><tbody>'+rows.join('')+'</tbody></table></div>'
const tr=(...cells)=>'<tr>'+cells.map(c=>'<td>'+c+'</td>').join('')+'</tr>'
let tab=0,d,room=null,kind='01',timer,dirty=false,seq=0,logPage=0,filters={},busy=false
function toast(text){clearTimeout(timer);$('#toast').textContent=text;$('#toast').hidden=false;timer=setTimeout(()=>$('#toast').hidden=true,4000)}
function ask(title,html,fn){
 $('#dialog h2').textContent=title;$('#dialog .body').innerHTML=html;dialog.showModal()
 $('#ok').onclick=()=>{dialog.close();run(fn)}
}
$('#cancel').onclick=()=>dialog.close()
function error(e){return e?.message||String(e)}
async function run(fn){if(busy)return; busy=true;try{await fn()}catch(e){toast(error(e))}finally{busy=false}}
async function save(payload,keep=false){
 const resp=await bridge.apiPost('manage',payload)
 if(!keep){dirty=false;await load()}
 toast(resp.message||'已保存')
}
async function load(){
 const n=++seq
 const resp=await bridge.apiGet('state')
 if(n!==seq)return
 d=resp
 if(!d.rooms)throw Error('请检查 WebUI 管理权限与插件版本')
 paint()
}
function safe(fn){if(!dirty){run(fn);return}ask('放弃未保存的修改？','重新加载后会丢失当前编辑内容。',async()=>{dirty=false;await fn()})}
$('#refresh').onclick=()=>safe(load)
function paint(){
 $('nav').innerHTML=tabs.map((x,i)=>'<button class="'+(i===tab?'active':'')+'">'+x+'</button>').join('')
 all('nav button').forEach((b,i)=>b.onclick=()=>safe(()=>{tab=i;room=null;filters={};logPage=0;paint()}))
 ;[overview,rooms,rooms,templates,logs,debug][tab]()
}
function stats(){
 return table(['数据源','状态','延迟','缓存','上次成功','下次计划'],Object.entries(d.stats).map(([k,s])=>tr(labels[k],s.error?'<span class="error">'+esc(s.error)+'</span>':s.ok?'<span class="chip">正常</span>':'暂无数据',s.ms!=null?s.ms+' ms':'—',!s.ok?'无':Date.now()/1000-s.ok>=d.cacheSeconds?'已过期':'有效',dt(s.ok),s.queued?'排队中':s.due?dt(s.due):'按需')))
}
function overview(){
 const groups=d.rooms.filter(r=>r.group),friends=d.rooms.filter(r=>!r.group&&Object.keys(r.members).length)
 let data=[['已开启群聊',groups.filter(r=>r.enabled).length+' / '+groups.length],['群内订阅人次',groups.reduce((n,r)=>n+Object.keys(r.members).length,0)],['私聊订阅人数',friends.length],['待发送批次',d.queue]]
 const notices=[d.cycle>d.requestedCycle&&'为满足全站限频，轮询周期已自动延长至 '+d.cycle+' 秒。',!d.ready&&'请先在插件配置中填写项目网址或联系邮箱，保存并重载后才会请求数据。',!d.auto&&'自动推送已暂停。',!d.alerts&&'未设置运维接收人，接口异常仅记录到日志。'].filter(Boolean)
 main.innerHTML=(notices.length?'<div class="tip">'+notices.join('<br>')+'</div>':'')+'<div class="metrics">'+data.map(([k,v])=>pane('','<small>'+k+'</small><strong>'+v+'</strong>')).join('')+'</div>'+
 '<div class="grid">'+pane('全局重置预测','<div class="stack">'+['24h','48h'].map(n=>{const p=d.forecast['rounded_'+n];return '<div>未来 '+n+'　<b>'+(p==null?'暂无数据':p+'%')+'</b><progress max="100" value="'+Number(p||0)+'"></progress></div>'}).join('')+'<small>最近重置　'+dt(d.last)+'</small></div>')+
 pane('当前设置',['自动推送|'+(d.auto?'开启':'暂停'),'群聊 @ 提醒|'+(d.at?'允许':'停用'),'轮询周期|'+d.cycle+' 秒','统一日报时间|'+d.clock+'（北京时间）'].map(v=>'<div class="row">'+v.split('|')[0]+'<b class="push">'+v.split('|')[1]+'</b></div>').join(''))+'</div>'+pane('接口检查',stats())+pane('最近记录',historyTable(d.recent))
}
function checks(sel,values){return '<div class="actions">'+Object.entries(d.names).map(([k,v])=>'<label><input type="checkbox" name="'+sel+'" value="'+k+'" '+(values.includes(k)?'checked':'')+'>'+k+' '+esc(v)+'</label>').join('')+'</div>'}
const selected=name=>all('input[name="'+name+'"]:checked').map(x=>x.value)
const roomName=r=>(r.group?'群 ':'好友 ')+r.target+' · '+r.pid+' / '+r.bot
function member(r,uid){
 const codes=Object.keys(r.members[uid]||{})
 ask(uid?'编辑订阅 · '+uid:'新增订阅成员','<div class="stack">'+(uid?'':'<input id="uid" placeholder="成员 QQ 号" inputmode="numeric">')+checks('member',codes)+'<small>取消全部勾选并确认，将移除该会话内的订阅。</small></div>',()=>save({op:'member',key:r.key,uid:uid||$('#uid').value.trim(),codes:selected('member')}))
}
function projectTags(codes){
 if(!codes.length)return '<span class="muted">无</span>'
 return '<span class="projects">'+codes.map(k=>
  '<span class="project"><b>'+esc(k)+'</b> '+esc(d.names[k]??'未知项目')+'</span>'
 ).join('')+'</span>'
}
function rooms(){
 const list=d.rooms.filter(r=>r.group===(tab===1)), r=list.find(x=>x.key===room)
 if(!r){
 main.innerHTML=pane(tabs[tab],'<input id="search" placeholder="搜索号码或机器人实例"><div id="results"></div>')
 function draw(){
 const hits=list.filter(x=>roomName(x).toLowerCase().includes($('#search').value.toLowerCase()))
 $('#results').innerHTML=hits.length?hits.map((x,i)=>{
  const status=x.group?(!x.enabled?'已关闭':Object.keys(x.since).length?'已开启':'已暂停'):Object.keys(x.since).length?'订阅中':'未推送'
  const summary=x.group?Object.keys(x.members).length+' 位订阅者':'已选 '+projectTags(Object.keys(x.members[x.target]||{}))
  return '<div class="row room-summary"><div class="wide">'+esc(roomName(x))+
   '<div class="selection muted">'+summary+'</div></div><span class="chip">'+status+'</span><button data-room="'+i+'">管理</button></div>'
 }).join(''):empty(list.length?'没有匹配的会话':'暂无记录。请先在 QQ 中发送 /codex。')
 all('[data-room]').forEach(b=>b.onclick=()=>{room=hits[b.dataset.room].key;rooms()})
 }
 $('#search').oninput=draw;draw();return
 }
 const uids=Object.keys(r.members)
 main.innerHTML='<div class="actions"><button id="back">‹ 返回列表</button><h3>'+esc(roomName(r))+'</h3>'+(r.group?'<button id="toggle" class="push '+(r.enabled?'danger':'primary')+'">'+(r.enabled?'关闭':'开启')+'本群推送</button>':'')+'</div>'+
 pane('订阅管理','<div class="actions"><b>当前生效项目</b><button id="add" class="push">'+(r.group?'添加成员':'编辑好友订阅')+'</button></div>'+
 '<div class="effective-projects">'+(Object.keys(r.since).length?projectTags(Object.keys(r.since)):empty('暂无生效项目'))+'</div>'+
 uids.map((u,i)=>'<div class="row member-row"><span>'+esc(u)+'</span><div class="wide selection"><small>'+(r.group?'已订阅 @':'已订阅')+'</small>'+projectTags(Object.keys(r.members[u]))+'</div><button data-user="'+i+'">编辑</button></div>').join(''))+
 (r.group?pane('本群配置','<p class="muted">未覆盖的项目跟随原生配置。恢复继承不影响群开关和成员名单。</p><div id="options"></div><div class="bar"><button id="reset">全部恢复继承</button><button id="apply" class="primary">保存群配置</button></div>'):'')
 $('#back').onclick=()=>safe(()=>{room=null;rooms()})
 $('#add').onclick=()=>safe(()=>member(r,r.group?'':r.target))
 all('[data-user]').forEach(b=>b.onclick=()=>safe(()=>member(r,uids[b.dataset.user])))
 if(!r.group)return
 $('#toggle').onclick=()=>safe(()=>ask($('#toggle').textContent+'？','将修改群 '+esc(r.target)+' 的推送开关，保留订阅记录。',()=>save({op:'toggle',key:r.key,enabled:!r.enabled})))
 $('#options').innerHTML=Object.entries(r.effective).map(([k,v])=>{
 let bool=typeof v==='boolean',current=k in r.over?(bool?String(v):'custom'):'inherit'
 let value=Array.isArray(v)?projectTags(v):esc(bool?v?'开启':'关闭':v)
 return '<div class="row"><div class="wide">'+esc(d.labels[k])+'<div class="selection muted">当前设置 '+value+'</div></div><select data-field="'+k+'">'+opt('inherit','继承全局',current)+(bool?opt('true','独立开启',current)+opt('false','独立关闭',current):opt('custom','自定义',current))+'</select>'+(bool?'':'<div style="width:100%" id="box-'+k+'" '+(current==='inherit'?'hidden':'')+'>'+(Array.isArray(v)?checks(k,v):'<input id="batch" type="number" min="1" max="100" value="'+v+'">')+'</div>')+'</div>'
 }).join('')
 $('#options').onchange=e=>{dirty=true;let k=e.target.dataset.field;if(k&&$('#box-'+k))$('#box-'+k).hidden=e.target.value==='inherit'}
 $('#reset').onclick=()=>ask('恢复本群全部继承？','本群独立设置将清除。',()=>save({op:'override',key:r.key,values:{}}))
 $('#apply').onclick=()=>run(()=>{const values={};for(const el of all('[data-field]')){const k=el.dataset.field;if(el.value!=='inherit')values[k]=el.value==='custom'?(k==='batch'?Number($('#batch').value):selected(k)):el.value==='true'}return save({op:'override',key:r.key,values})})
}

function kindSelect(){return '<select id="kind">'+Object.keys(d.templates).sort().map(k=>opt(k,k==='08r'?'08 服务恢复':k==='08'?'08 服务故障':k+' '+d.names[k],kind)).join('')+'</select>'}
function testRow(){
 return '<div class="actions"><select class="wide" id="target">'+opt('','请选择一个已记录会话')+d.rooms.map(r=>opt(r.key,roomName(r))).join('')+'</select><button id="test">发送测试</button></div><small>测试会真实发送到所选会话，即使该群未开启推送。使用模拟数据，不 @ 成员。</small>'
}
function bindTest(){
 $('#test').onclick=()=>{let key=$('#target').value,r=d.rooms.find(x=>x.key===key);if(!r)return toast('请先选择接收会话')
 ask('确认发送测试消息？','目标为 '+esc(roomName(r))+'，不会影响正式推送。',()=>save({op:'test',key,confirm:key,kind,text:$('#editor')?.value??d.templates[kind]},true))}
}
function preview(){
 const text=$('#editor')?.value??d.templates[kind], fields=d.fields[kind]
 const bad=Array.from(text.matchAll(/\{([^{}]*)\}/g)).filter(m=>!fields.includes(m[1]))
 const err=bad.length?'未知变量 '+bad[0][0]:/[{}]/.test(text.replace(/\{[a-z_0-9]+\}/g,''))?'请检查括号':(text.match(/\{mentions\}/g)||[]).length>1?'仅允许一处 @ 占位符':!text.replace('{mentions}','').trim()?'请输入正文':/\[cq:/i.test(text)?'不支持 CQ 码':''
 $('#validation').textContent=err
 if($('#save'))$('#save').disabled=Boolean(err)
 $('#test').disabled=Boolean(err)
 const ex={...d.example,mentions:$('#showAt').checked?d.example.mentions:''}
 const lines=text.split('\n')
 if(ex.mentions&&!text.includes('{mentions}'))lines.splice(1,0,'{mentions}')
 $('#preview').textContent=lines.join('\n').replace(/\{(\w+)\}/g,(v,k)=>fields.includes(k)?ex[k]:v).replace(/\n{3,}/g,'\n\n').trim()+'\n\n'+d.source
}
function previewBox(){return pane('消息预览','<div class="stack"><label><input id="showAt" type="checkbox" checked>模拟群内 @ 成员</label><pre id="preview"></pre><div class="error" id="validation"></div>'+testRow()+'</div>')}
function templates(){
 main.innerHTML='<div class="actions">'+kindSelect()+'<button id="export" class="push">导出模板</button><button id="import">导入模板</button></div><div class="grid">'+pane('消息模板','<div class="stack"><p class="muted">所有会话共用。点击变量插入，来源由插件自动追加。</p><textarea id="editor" maxlength="1600" spellcheck="false"></textarea><div id="variables" class="actions">'+d.fields[kind].map(x=>'<button>{'+x+'}</button>').join('')+'</div><div class="bar"><button id="restore">恢复默认</button><button id="save" class="primary">保存模板</button></div></div>')+previewBox()+'</div>'
 const t=$('#editor');t.value=d.templates[kind]
 t.oninput=()=>{dirty=t.value!==d.templates[kind];preview()}
 $('#kind').onchange=e=>{const v=e.target.value;e.target.value=kind;safe(()=>{kind=v;templates()})}
 all('#variables button').forEach(b=>b.onclick=()=>{t.setRangeText(b.textContent,t.selectionStart,t.selectionEnd,'end');t.focus();t.oninput()})
 $('#restore').onclick=()=>{t.value=d.builtins[kind];t.oninput();toast('已载入默认文案，保存后生效。')}
 $('#save').onclick=()=>run(()=>save({op:'template',items:{[kind]:t.value}}))
 $('#export').onclick=()=>{const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([JSON.stringify(d.templates,null,2)],{type:'application/json'}));a.download='codex-templates.json';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),3000)}
 $('#import').onclick=()=>{const input=document.createElement('input');input.type='file';input.accept='.json';input.onchange=()=>run(async()=>{const file=input.files[0];if(!file)return;if(file.size>90000)throw Error('模板文件过大');const items=JSON.parse(await file.text());ask('确认导入模板？','将覆盖文件中的 '+Object.keys(items).length+' 项模板及当前未保存的修改。',()=>save({op:'template',items}))});input.click()}
 $('#showAt').onchange=preview;bindTest();preview()
}
function historyTable(rows){
 return rows.length?table(['时间','会话','项目','结果','内容'],rows.map(r=>tr(dt(r.at),esc(r.room||'系统'),esc(r.kind),esc(r.result),'<details><summary>查看</summary><pre>'+esc(r.detail)+'</pre></details>'))):empty('暂无符合条件的记录')
}
async function logs(){
 const n=++seq
 main.innerHTML=pane('推送记录','<div class="actions"><label>北京日期 <input type="date" id="day" value="'+esc(filters.day)+'"></label><select id="room">'+opt('','全部会话')+d.rooms.map(r=>opt(r.key,roomName(r),filters.room)).join('')+'</select><select id="type">'+opt('','全部项目')+Object.entries(d.names).map(([k,v])=>opt(k,v,filters.kind)).join('')+'</select><select id="result">'+opt('','全部结果')+['成功','降级','跳过','未知','失败','异常','恢复','去重','测试','保存','检查'].map(k=>opt(k,k,filters.result)).join('')+'</select></div><div id="records">正在加载…</div><div class="bar"><button id="prev">上一页</button>第 '+(logPage+1)+' 页<button id="next">下一页</button></div>')
 try{
 const resp=await bridge.apiGet('state',{logs:'1',...filters,page:logPage});if(n!==seq)return
 $('#records').innerHTML=historyTable(resp.rows)
 $('#prev').disabled=logPage===0;$('#next').disabled=!resp.more
 $('#prev').onclick=()=>{logPage--;logs()};$('#next').onclick=()=>{logPage++;logs()}
 all('main select, #day').forEach(el=>el.onchange=()=>{logPage=0;filters={day:$('#day').value,room:$('#room').value,kind:$('#type').value,result:$('#result').value};logs()})
 }catch(e){if(n===seq)$('#records').textContent=error(e)}
}
function debug(){
 main.innerHTML=pane('接口检测',stats()+'<div class="actions">'+Object.entries(labels).map(([k,v])=>'<button data-check="'+k+'">检查'+v+'</button>').join('')+'</div><small>检测会读取真实公开数据，遵守统一请求间隔。新事件沿用正常通知规则。</small>')+pane('最近异常',historyTable(d.errors))+kindSelect()+previewBox()
 all('[data-check]').forEach(b=>b.onclick=()=>run(()=>save({op:'check',src:b.dataset.check})))
 $('#kind').onchange=e=>{kind=e.target.value;preview()}
 $('#showAt').onchange=preview;bindTest();preview()
}
try{
 if(!bridge)throw Error('请从 AstrBot WebUI 打开此页面。')
 await bridge.ready()
 await load()
}catch(e){main.textContent=error(e)}
