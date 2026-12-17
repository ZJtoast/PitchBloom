'use strict'
const fs = require('node:fs')
const path = require('node:path')
const {Readable} = require('node:stream')
const {randomUUID} = require('node:crypto')

function safeName(name){
  if (typeof name!=='string'||!name||name.length>180||/[<>:"/\\|?*\x00-\x1f]/.test(name)||
      /^(con|prn|aux|nul|com\d|lpt\d)(\.|$)/i.test(name)||/[. ]$/.test(name))
    throw Error('无效的名称')
  return name
}

function recording(root,name,track=0) {
  if (![0,1,2].includes(track)) throw Error('无效的录音名或音轨')
  safeName(name)
  const file=path.join(root,name+['.wav','_vocals.wav','_instrumental.wav'][track])
  const info=fs.lstatSync(file,{throwIfNoEntry:false})
  if(info&&!info.isFile())throw Error('无效的录音文件')
  return file
}

function wave(file) {
  const fd=fs.openSync(file,'r')
  try{
    const head=Buffer.alloc(8192)
    const count=fs.readSync(fd,head,0,head.length,0)
    let bytes,frame
    for(let i=12;i+8<=count;){
      const id=head.toString('ascii',i,i+4), length=head.readUInt32LE(i+4)
      if(id==='fmt '&&i+24<=count){
        bytes=head.readUInt32LE(i+16)
        frame=head.readUInt16LE(i+20)
      }
      if(id==='data'&&bytes&&frame){
        return {header:head.subarray(0,i+8),length,bytes,frame}
      }
      i+=8+length+(length%2)
    }
    throw Error('无法读取录音')
  }finally{fs.closeSync(fd)}
}

function audioResponse(file,range,preview){
  const size=fs.statSync(file).size
  const headers={'Content-Type':'audio/wav','Cache-Control':'no-store','Accept-Ranges':'bytes'}
  if(preview!=null){
    const {header,length,bytes}=wave(file)
    const offset=Math.max(0,Math.trunc(+preview||0))*bytes
    const n=Math.max(0,Math.min(length-offset,14*bytes))
    header.writeUInt32LE(n+header.length-8,4)
    header.writeUInt32LE(n,header.length-4)
    const buf=Buffer.alloc(header.length+n)
    header.copy(buf)
    const fd=fs.openSync(file,'r')
    try{if(n)fs.readSync(fd,buf,header.length,n,header.length+offset)}finally{fs.closeSync(fd)}
    return new Response(buf,{headers})
  }
  const partial=/^bytes=(\d+)-(\d*)$/.exec(range||'')
  const start=partial?Number(partial[1]):0
  const end=partial&&partial[2]?Math.min(+partial[2],size-1):size-1
  if(start>end)return new Response(null,{status:416,headers:{'Content-Range':'bytes */'+size}})
  headers['Content-Length']=String(end-start+1)
  if(partial)headers['Content-Range']='bytes '+start+'-'+end+'/'+size
  const stream=Readable.toWeb(fs.createReadStream(file,{start,end}))
  return new Response(stream,{headers,status:partial?206:200})
}

function localTakes(root,active) {
  if(!fs.existsSync(root))return []
  const takes=[]
  for(const filename of fs.readdirSync(root)){
    if(!/\.wav$/i.test(filename))continue
    const name=filename.slice(0,-4)
    if(name===active)continue
    try{
      const file=recording(root,name)
      const {length,bytes}=wave(file)
      takes.push({name,plain:true,tracks:[0],duration:length/bytes,date:fs.statSync(file).mtimeMs/1000})
    }catch{ /* A damaged file must not hide the rest of the library. */ }
  }
  return takes
}
function changeLocal(root,action,data){
  const file=recording(root,data.name)
  if(action==='discard'){
    const trash=path.join(root,'.trash',randomUUID())
    fs.mkdirSync(trash,{recursive:true})
    fs.renameSync(file,path.join(trash,path.basename(file)))
  }else if(action==='rename'){
    const dest=recording(root,data.new)
    if(fs.existsSync(dest))throw Error('这个名称已被使用')
    fs.renameSync(file,dest)
  }else throw Error('操作不可用')
  return {}
}
function streamFile(file,mime,range){
  const size=fs.statSync(file).size
  const headers={'Content-Type':mime||'audio/webm','Cache-Control':'no-store','Accept-Ranges':'bytes'}
  const partial=/^bytes=(\d+)-(\d*)$/.exec(range||'')
  const start=partial?Number(partial[1]):0
  const end=partial&&partial[2]?Math.min(+partial[2],size-1):size-1
  if(start>end)return new Response(null,{status:416,headers:{'Content-Range':'bytes */'+size}})
  headers['Content-Length']=String(end-start+1)
  if(partial)headers['Content-Range']='bytes '+start+'-'+end+'/'+size
  const stream=Readable.toWeb(fs.createReadStream(file,{start,end}))
  return new Response(stream,{headers,status:partial?206:200})
}

function coverFolder(root,take){
  return path.join(root,safeName(take))
}
function readCoverIndex(dir){
  const idx=path.join(dir,'index.json')
  if(!fs.existsSync(idx))return []
  try{
    const raw=JSON.parse(fs.readFileSync(idx,'utf8'))
    return Array.isArray(raw)?raw.filter(it=>it&&it.id&&it.file&&fs.existsSync(path.join(dir,it.file))):[]
  }catch{return []}
}
function writeCoverIndex(dir,items){
  fs.mkdirSync(dir,{recursive:true})
  fs.writeFileSync(path.join(dir,'index.json'),JSON.stringify(items))
}
function listCovers(root,take){
  const dir=coverFolder(root,take)
  return readCoverIndex(dir).sort((a,b)=>(b.date||0)-(a.date||0))
}
function saveCover(root,take,data){
  const dir=coverFolder(root,take)
  fs.mkdirSync(dir,{recursive:true})
  const items=readCoverIndex(dir)
  const id=randomUUID()
  const mime=String(data.mime||'audio/webm').split(';')[0]
  const ext=mime.includes('ogg')?'.ogg':mime.includes('wav')?'.wav':mime.includes('mp4')||mime.includes('m4a')?'.m4a':'.webm'
  const file=id+ext
  const buf=Buffer.from(String(data.data||''),'base64')
  if(!buf.length)throw Error('跟唱音频为空')
  fs.writeFileSync(path.join(dir,file),buf)
  const existingNames=new Set(items.map(i=>i.name))
  let name=String(data.name||'').trim()
  if(!name){
    let n=items.length+1
    while(existingNames.has('跟唱 '+n))n++
    name='跟唱 '+n
  }
  const item={
    id,name,file,mime,
    offset:Math.max(0,Number(data.offset)||0),
    duration:Math.max(0,Number(data.duration)||0),
    date:Date.now()/1000
  }
  items.unshift(item)
  writeCoverIndex(dir,items)
  return {item,items}
}
function renameCover(root,take,id,newName){
  const name=String(newName||'').trim()
  if(!name||name.length>120)throw Error('名称不能为空')
  const dir=coverFolder(root,take)
  const items=readCoverIndex(dir)
  const hit=items.find(i=>i.id===id)
  if(!hit)throw Error('找不到该跟唱音频')
  if(items.some(i=>i.id!==id&&i.name.toLowerCase()===name.toLowerCase()))throw Error('这个名称已被使用')
  hit.name=name
  writeCoverIndex(dir,items)
  return {items}
}
function deleteCover(root,take,id){
  const dir=coverFolder(root,take)
  const items=readCoverIndex(dir)
  const idx=items.findIndex(i=>i.id===id)
  if(idx<0)throw Error('找不到该跟唱音频')
  const [removed]=items.splice(idx,1)
  fs.rmSync(path.join(dir,removed.file),{force:true})
  writeCoverIndex(dir,items)
  return {items}
}
function coverFile(root,take,id){
  const dir=coverFolder(root,take)
  const hit=readCoverIndex(dir).find(i=>i.id===id)
  if(!hit)throw Error('找不到该跟唱音频')
  return {file:path.join(dir,hit.file),mime:hit.mime||'audio/webm'}
}
function migrateCovers(root,oldTake,newTake){
  try{
    const src=coverFolder(root,oldTake),dst=coverFolder(root,newTake)
    if(fs.existsSync(src)&&!fs.existsSync(dst))fs.renameSync(src,dst)
  }catch{}
}
function removeCovers(root,take){
  try{
    const dir=coverFolder(root,take)
    if(fs.existsSync(dir))fs.rmSync(dir,{recursive:true,force:true})
  }catch{}
}
module.exports={recording,audioResponse,streamFile,localTakes,changeLocal,listCovers,saveCover,renameCover,deleteCover,coverFile,migrateCovers,removeCovers}
