'use strict'
const fs = require('node:fs')
const path = require('node:path')
const {Readable} = require('node:stream')
const {randomUUID} = require('node:crypto')

function recording(root,name,track=0) {
  if (typeof name!=='string'||!name||name.length>180||/[<>:"/\\|?*\x00-\x1f]/.test(name)||
      /^(con|prn|aux|nul|com\d|lpt\d)(\.|$)/i.test(name)||/[. ]$/.test(name)||
      ![0,1,2].includes(track)) throw Error('无效的录音名或音轨')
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
module.exports={recording,audioResponse,localTakes,changeLocal}
