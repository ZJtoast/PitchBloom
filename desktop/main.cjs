'use strict'
const {app,protocol,session,screen,BrowserWindow,dialog,shell,net,Menu}=require('electron')
const fs=require('node:fs')
const path=require('node:path')
const {Engine,install,pythonIn}=require('./engine.cjs')
const {translationService}=require('./translation.cjs')
const {locations,scan,verify,download,clearCache}=require('./models.cjs')
const {audioResponse,streamFile,recording,localTakes,changeLocal,listCovers,saveCover,renameCover,deleteCover,coverFile,migrateCovers,removeCovers}=require('./audio.cjs')

const origin='pitchbloom://studio/'
protocol.registerSchemesAsPrivileged([{scheme:'pitchbloom',privileges:{
  standard:true,secure:true,supportFetchAPI:true,corsEnabled:true,stream:true
}}])
app.setAppUserModelId('com.zjtoast.pitchbloom')
const test=!app.isPackaged&&process.argv.includes('--check')?require('../tests/electron.cjs'):null
const store=test?test.store:path.join(app.getPath('appData'),'PitchBloom')
app.setPath('userData',store)
const configFile=path.join(store,'installation.json')
const base=app.isPackaged?process.env.PORTABLE_EXECUTABLE_DIR||path.dirname(process.execPath):app.getAppPath()
const src=app.isPackaged?path.join(process.resourcesPath,'engine','src'):path.join(base,'src')
const bundledPython=app.isPackaged?path.join(process.resourcesPath,'engine','python','python.exe'):path.join(base,'build','embed-python','python.exe')
const local=path.join(process.env.LOCALAPPDATA||store,'PitchBloom')
const wavDir=path.join(local,'Recordings')
const coversDir=path.join(local,'Covers')
let config={}
try{config=JSON.parse(fs.readFileSync(configFile,'utf8'))}catch{}
const home=process.env.PITCHBLOOM_HOME ||
  (fs.existsSync(pythonIn(base))?base:config.home&&fs.existsSync(pythonIn(config.home))?config.home:path.join(local,'engine-0.2'))
const state={busy:false,downloading:false,ready:false,env:false,items:[],message:'',error:'',activeName:'',activeSource:'',speed:0}
let rows=[],engine,win,abort,closing=false
function saveConfig(){
  fs.mkdirSync(store,{recursive:true})
  fs.writeFileSync(configFile,JSON.stringify(config))
}
function launchWorker(){
  return new Engine(home,src,config.models,bundledPython)
}
const translation=translationService(
  ()=>locations(home,config.models),
  ()=>new Engine(home,src,config.models,bundledPython,'translation.py'),
  (url,opt)=>net.fetch(url,opt),
  async mb=>(await dialog.showMessageBox(win,{
    type:'question',title:'日译中',message:'下载日译中模型（约 '+mb+' MB）？',
    detail:'下载一次就能离线翻译。歌词和录音只在本机处理。',
    buttons:['下载','取消'],cancelId:1
  })).response===0
)

async function check(){
  state.ready=false
  state.message='正在核对本机模型'
  state.env=fs.existsSync(pythonIn(home,bundledPython))
  rows=scan(locations(home,config.models))
  config.verified??={}
  await verify(rows,config.verified,f=>{state.message='正在校验 '+f.name})
  if(state.env){
    if(!engine)engine=launchWorker()
    const flags=await engine.call('ping')
    if(flags.missing?.length){
      state.env=false
      state.error='分析环境缺少 '+flags.missing.join('、')
    }else if(!flags.engine&&rows.every(r=>r.state==='ok'))throw Error('音高模型路径与分析环境不一致，请重新选择模型目录')
  }
  state.ready=state.env&&rows.every(r=>r.state==='ok')
  if(state.ready)config.home=home
  saveConfig()
  state.message=''
}
function start(action){
  if(state.busy)return
  state.busy=true;state.error=''
  Promise.resolve().then(action).catch(e=>{
    state.error=e.name==='AbortError'?'下载已暂停，可继续下载':e.message
  }).finally(()=>{state.busy=false;state.downloading=false;state.activeName='';state.activeSource='';state.speed=0;state.message='';abort=null})
}
function report(){
  const groups={}
  let totalBytes=0,doneBytes=0,cacheBytes=0
  for(const r of rows){
    const item=groups[r.name]??={name:r.name,total:0,done:0,missing:0,cacheBytes:0,invalid:false,checking:false,active:state.activeName===r.name,
      source:config.sources?.[r.name]||'auto',sources:(r.sources||[]).map(s=>({id:s.id,label:s.label}))}
    item.total+=r.bytes
    item.done+=r.state==='ok'?r.bytes:(r.done||0)
    if(r.state==='invalid'||r.state==='missing')item.missing+=r.bytes
    if(r.state!=='ok')item.cacheBytes+=r.cacheBytes||0
    if(r.state==='invalid')item.invalid=true
    if(r.state==='check')item.checking=true
    totalBytes+=r.bytes
    doneBytes+=r.state==='ok'?r.bytes:(r.done||0)
    if(r.state!=='ok')cacheBytes+=r.cacheBytes||0
  }
  return {...state,totalBytes,doneBytes,cacheBytes,items:Object.values(groups)}
}
async function setup(action,data={}){
  if(action==='status')return report()
  if(action==='pause'){abort?.abort();return {}}
  if(action==='source'){
    if(state.downloading)throw Error('请先暂停下载再切换链接')
    config.sources??={}
    if(data.name==='*'){
      for(const r of rows){
        const list=r.sources||[]
        if(data.source==='auto')config.sources[r.name]='auto'
        else if(data.source==='mirror'&&list.length>1)config.sources[r.name]=list[0].id
        else if(data.source==='origin'&&list.length>1)config.sources[r.name]=list[list.length-1].id
      }
    }else if(data.name){
      config.sources[data.name]=String(data.source||'auto')
    }
    saveConfig()
    return report()
  }
  if(state.busy||state.ready)throw Error('请稍候')
  if(action==='clear-cache'){
    clearCache(rows,data.name||'')
    state.error=''
    return report()
  }
  if(action==='python'){
    await shell.openExternal('https://www.python.org/downloads/windows/')
    return {}
  }
  if(action==='choose'){
    const pick=await dialog.showOpenDialog(win,{title:'选择已有的 models 目录',properties:['openDirectory']})
    if(pick.canceled)return {}
    const dir=pick.filePaths[0]
    if(!fs.existsSync(path.join(dir,'rmvpe.pt'))&&!fs.existsSync(path.join(dir,'faster-whisper-large-v3-turbo')))
      throw Error('请选中含 rmvpe.pt 或识词模型的 models 目录')
    if(engine)await engine.close()
    engine=null;config.models=dir;saveConfig()
    start(check)
  }else if(action==='retry')start(check)
  else if(action==='install')start(async()=>{
    if(engine)await engine.close()
    engine=null
    state.message='正在安装分析组件'
    await install(home,src,text=>{state.message=text})
    await check()
  })
  else if(action==='download')start(async()=>{
    const names=Array.isArray(data.names)&&data.names.length?new Set(data.names):null
    const queue=rows.filter(r=>r.state!=='ok'&&(!names||names.has(r.name)))
    if(!queue.length)return
    abort=new AbortController()
    state.downloading=true
    for(const row of queue){
      state.activeName=row.name
      state.activeSource=''
      state.speed=0
      state.message='正在连接 '+row.name
      let lastTime=Date.now(),lastBytes=row.done||0
      const choice=config.sources?.[row.name]||'auto'
      await download(row,(url,opt)=>net.fetch(url,opt),done=>{
        row.done=done
        row.cacheBytes=done
        const now=Date.now(),dt=(now-lastTime)/1000
        if(dt>=0.4){
          state.speed=Math.max(0,(done-lastBytes)/dt)
          lastTime=now;lastBytes=done
        }
        const pct=Math.min(100,Math.floor(100*done/row.bytes))
        state.message='正在下载 '+row.name+(state.activeSource?'（'+state.activeSource+'）':'')+'  '+pct+'%'
      },abort.signal,choice,src=>{
        state.activeSource=src.label
        state.message='正在连接 '+row.name+'（'+src.label+'）'
      })
      row.state='ok'
      row.done=row.bytes
      row.cacheBytes=0
    }
    state.downloading=false
    state.activeName=''
    state.activeSource=''
    state.speed=0
    await check()
  })
  else throw Error('未知操作')
  return {}
}

async function api(action,data){
  if(action.startsWith('setup-'))return setup(action.slice(6),data)
  if(!state.ready||closing)throw Error('请先安装并校验模型')
  if(action.startsWith('translation-'))return translation.call(action,data)
  if(action==='covers-list')return listCovers(coversDir,data.take)
  if(action==='covers-save')return saveCover(coversDir,data.take,data)
  if(action==='covers-rename')return renameCover(coversDir,data.take,data.id,data.name)
  if(action==='covers-delete')return deleteCover(coversDir,data.take,data.id)
  if(action==='list')return (await engine.call('list')).concat(localTakes(wavDir))
  if(data.plain){
    const res=changeLocal(wavDir,action,data)
    if(action==='rename')migrateCovers(coversDir,data.name,data.new)
    if(action==='discard')removeCovers(coversDir,data.name)
    return res
  }
  if(!['ping','processing','discard','pauseMusic','mic','micFrames','quality','frames','open','transcribe','rename','start','stop','record','save'].includes(action))
    throw Error('无效操作')
  if(action==='start'||action==='record'||action==='transcribe'){
    if(rows.some(row=>fs.statSync(row.path,{throwIfNoEntry:false})?.size!==row.bytes)){
      state.ready=false
      win.loadURL(origin+'setup.html')
      start(check)
      throw Error('模型文件已变化')
    }
  }
  const result=await engine.call(action,data)
  if(action==='rename')migrateCovers(coversDir,data.name,data.new)
  if(action==='discard')removeCovers(coversDir,data.name)
  return result
}
const types={'.html':'text/html; charset=utf-8','.js':'text/javascript; charset=utf-8','.css':'text/css','.svg':'image/svg+xml','.ico':'image/x-icon','.png':'image/png'}
async function handle(req){
  try{
    const url=new URL(req.url)
    if(!req.url.startsWith(origin))return new Response(null,{status:403})
    if(url.pathname.startsWith('/api/')&&req.method==='POST'){
      if(req.headers.get('X-Yinyu')!=='1')throw Error('无效请求')
      const data=await req.json()
      return Response.json(await api(url.pathname.slice(5),data),{headers:{'Cache-Control':'no-store'}})
    }
    if(url.pathname==='/audio-cover'&&state.ready){
      const q=url.searchParams
      const {file,mime}=coverFile(coversDir,q.get('take'),q.get('id'))
      return streamFile(file,mime,req.headers.get('Range'))
    }
    if(url.pathname==='/audio'&&state.ready){
      const q=url.searchParams
      const root=q.has('plain')?wavDir:path.join(home,'cache')
      return audioResponse(recording(root,q.get('name'),Number(q.get('track'))),
        req.headers.get('Range'),q.get('preview'))
    }
    const name=url.pathname.slice(1)||'index.html'
    const mime=types[path.extname(name)]
    if(!mime||!/^[a-zA-Z0-9_.-]+$/.test(name))return new Response(null,{status:404})
    if(name==='index.html'&&!state.ready)return new Response(null,{status:403})
    const content=await fs.promises.readFile(path.join(app.getAppPath(),'web',name))
    return new Response(content,{headers:{'Content-Type':mime,'Cache-Control':'no-store',
      'Content-Security-Policy':"default-src 'self'; style-src 'self' 'unsafe-inline'; worker-src 'self'; media-src 'self' blob:; object-src 'none'; base-uri 'none'; frame-src 'none'"}})
  }catch(e){return Response.json({error:e.message},{status:400})}
}

async function open(){
  Menu.setApplicationMenu(null)
  protocol.handle('pitchbloom',handle)
  session.defaultSession.setPermissionRequestHandler((wc,permission,cb,details)=>{
    cb(wc===win?.webContents&&wc.getURL().startsWith(origin)&&permission==='media'&&!details.mediaTypes?.includes('video'))
  })
  const area=screen.getPrimaryDisplay().workArea
  const width=Math.round(Math.min(area.width*.94,area.height*2.35))
  const height=Math.round(Math.min(area.height*.9,Math.max(650,width/2.08)))
  win=new BrowserWindow({
    width,height,x:area.x+Math.round((area.width-width)/2),y:area.y+Math.round((area.height-height)/2),
    minWidth:Math.min(760,width),minHeight:Math.min(500,height),title:'PitchBloom',show:false,
    icon:path.join(app.getAppPath(),'assets','PitchBloom.ico'),backgroundColor:'#faf7f4',
    webPreferences:{nodeIntegration:false,sandbox:true,contextIsolation:true,backgroundThrottling:false,
      autoplayPolicy:'no-user-gesture-required',devTools:!app.isPackaged}
  })
  win.webContents.setWindowOpenHandler(()=>({action:'deny'}))
  win.webContents.on('will-navigate',(event,url)=>{if(![origin,origin+'index.html',origin+'setup.html'].includes(url))event.preventDefault()})
  win.on('close',async e=>{
    if(closing)return
    e.preventDefault()
    if(engine?.recording&&dialog.showMessageBoxSync(win,{message:'保存当前内录并退出？',buttons:['继续录制','保存并退出'],cancelId:0})!==1)return
    closing=true
    try{
      if(engine?.recording)await engine.call('save',{language:await win.webContents.executeJavaScript('document.getElementById("language")?.value||""')})
      abort?.abort()
      win.destroy()
      await Promise.all([engine?.close(),translation.close()])
    }catch(error){
      if(!win.isDestroyed())closing=false
      dialog.showErrorBox('PitchBloom',error.message)
    }
    if(closing)app.quit()
  })
  start(check)
  await win.loadURL(origin+'setup.html')
  if(test)await test.inspect(win)
  else win.show()
}
if(!app.requestSingleInstanceLock())app.quit()
else{
  app.on('second-instance',()=>{if(win&&!closing){if(win.isMinimized())win.restore();win.show();win.focus()}})
  app.on('window-all-closed',()=>{if(!closing)app.quit()})
  app.whenReady().then(open).catch(e=>{if(test)test.fail(e);else dialog.showErrorBox('PitchBloom',e.message);app.quit()})
}
