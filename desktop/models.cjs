'use strict'
const fs=require('node:fs')
const path=require('node:path')
const os=require('node:os')
const {createHash}=require('node:crypto')
const {pipeline}=require('node:stream/promises')
const {Readable,Transform}=require('node:stream')
const manifest=require('./weights.json')

function locations(home,override,env=process.env){
  const torch=env.TORCH_HOME || path.join(env.XDG_CACHE_HOME||path.join(os.homedir(),'.cache'),'torch')
  const shared=path.join(env.LOCALAPPDATA||os.homedir(),'PitchBloom','models')
  const roots=[override,env.PITCHBLOOM_MODELS,path.join(home,'models'),shared].filter(Boolean)
  return {torch:[torch],models:[...new Set(roots)]}
}

async function digest(file){
  const hash=createHash('sha256')
  for await(const block of fs.createReadStream(file,{highWaterMark:1024*1024}))hash.update(block)
  return hash.digest('hex')
}

function sourcesFor(url){
  const whisperPrefix='https://huggingface.co/deepdml/faster-whisper-large-v3-turbo-ct2/resolve/main/'
  if(url.startsWith(whisperPrefix)){
    const tail=url.slice(whisperPrefix.length)
    return [
      {id:'modelscope',label:'ModelScope 魔搭（主）',url:'https://www.modelscope.cn/models/mobiuslabsgmbh/faster-whisper-large-v3-turbo/resolve/master/'+tail},
      {id:'modelscope-alt',label:'ModelScope 魔搭（备）',url:'https://www.modelscope.cn/models/Tiandong/faster-whisper-large-v3-turbo-ct2/resolve/master/'+tail},
      {id:'hf-mirror',label:'hf-mirror 镜像',url:url.replace('https://huggingface.co/','https://hf-mirror.com/')},
      {id:'huggingface',label:'HuggingFace 官方',url}
    ]
  }
  if(url==='https://huggingface.co/lj1995/VoiceConversionWebUI/resolve/main/rmvpe.pt'){
    return [
      {id:'modelscope',label:'ModelScope 魔搭',url:'https://www.modelscope.cn/models/jaman21/rmvpe/resolve/master/rmvpe.pt'},
      {id:'hf-mirror',label:'hf-mirror 镜像',url:url.replace('https://huggingface.co/','https://hf-mirror.com/')},
      {id:'huggingface',label:'HuggingFace 官方',url}
    ]
  }
  if(url.startsWith('https://huggingface.co/')){
    return [
      {id:'hf-mirror',label:'hf-mirror 镜像',url:url.replace('https://huggingface.co/','https://hf-mirror.com/')},
      {id:'huggingface',label:'HuggingFace 官方',url}
    ]
  }
  if(url.startsWith('https://github.com/')||url.startsWith('https://raw.githubusercontent.com/')){
    return [
      {id:'gh-proxy',label:'gh-proxy 镜像',url:'https://gh-proxy.com/'+url},
      {id:'ghfast',label:'ghfast 镜像',url:'https://ghfast.top/'+url},
      {id:'github',label:'GitHub 官方',url}
    ]
  }
  if(url.startsWith('https://dl.fbaipublicfiles.com/'))return [{id:'meta',label:'Meta 官方',url}]
  if(url.startsWith('https://download.pytorch.org/'))return [{id:'pytorch',label:'PyTorch 官方',url}]
  return [{id:'origin',label:'默认链接',url}]
}

function partialBytes(file){
  let total=0
  const dir=path.dirname(file),base=path.basename(file)
  const p=fs.statSync(file+'.part',{throwIfNoEntry:false})
  if(p?.isFile())total+=p.size
  try{
    for(const name of fs.readdirSync(dir)){
      if(name.startsWith(base+'.part.invalid-')||name.startsWith(base+'.backup-')){
        const s=fs.statSync(path.join(dir,name),{throwIfNoEntry:false})
        if(s?.isFile())total+=s.size
      }
    }
  }catch{}
  return total
}

function scan(roots,files=manifest){
  // A model and its tokenizer/configuration must come from one folder.
  const groups=new Map()
  for(const item of files){
    if(!groups.has(item.name))groups.set(item.name,[])
    groups.get(item.name).push(item)
  }
  const rows=[]
  for(const group of groups.values()){
    const folders=roots[group[0].root]
    const primary=group.find(f=>f.bytes===Math.max(...group.map(i=>i.bytes)))
    const root=folders.find(dir=>fs.existsSync(path.join(dir,primary.file))) || folders[0]
    for(const f of group){
      const file=path.join(root,f.file)
      const stat=fs.statSync(file,{throwIfNoEntry:false})
      const part=fs.statSync(file+'.part',{throwIfNoEntry:false})
      rows.push({...f,path:file,stamp:stat?[stat.size,stat.mtimeMs,stat.ctimeMs].join(':'):'',
        done:stat?.isFile()&&stat.size===f.bytes?f.bytes:part?.isFile()?Math.min(part.size,f.bytes):0,
        cacheBytes:partialBytes(file),
        sources:sourcesFor(f.url),
        state:!stat?'missing':stat.isFile()&&stat.size===f.bytes?'check':'invalid'})
    }
  }
  return rows
}

function clearCache(rows,name){
  let removed=0
  for(const row of rows){
    if(name&&row.name!==name)continue
    const dir=path.dirname(row.path),base=path.basename(row.path)
    const files=[row.path+'.part']
    if(row.state==='invalid')files.push(row.path)
    try{
      for(const entry of fs.readdirSync(dir)){
        if(entry.startsWith(base+'.part.invalid-')||entry.startsWith(base+'.backup-'))
          files.push(path.join(dir,entry))
      }
    }catch{}
    for(const target of files){
      const s=fs.statSync(target,{throwIfNoEntry:false})
      if(s?.isFile()){
        fs.rmSync(target,{force:true})
        removed+=s.size
      }
    }
    if(row.state!=='ok'){
      row.done=0
      row.cacheBytes=partialBytes(row.path)
      if(row.state==='invalid'&&!fs.existsSync(row.path))row.state='missing'
    }
  }
  return removed
}

async function verify(rows,cache,onProgress=()=>{}){
  for(const row of rows){
    if(row.state!=='check')continue
    const key=row.stamp+':'+row.sha256
    if(cache[row.path]!==key){
      onProgress(row)
      if(await digest(row.path)!==row.sha256){row.state='invalid';row.done=0;continue}
      cache[row.path]=key
    }
    row.state='ok'
    row.done=row.bytes
  }
  return rows
}

function pickSources(url,choice){
  const list=sourcesFor(url)
  if(!choice||choice==='auto')return list
  const hit=list.find(s=>s.id===choice)
  return hit?[hit]:list
}

async function downloadFrom(row,url,get,progress,signal){
  const partial=row.path+'.part'
  fs.mkdirSync(path.dirname(row.path),{recursive:true})
  let start=fs.statSync(partial,{throwIfNoEntry:false})?.size||0
  if(start>=row.bytes)start=0
  const response=await get(url,{headers:start?{Range:'bytes='+start+'-'}:{},signal})
  if(!response.ok)throw Error(row.name+' 下载失败（HTTP '+response.status+'）')
  if(response.status===206){
    if(!response.headers.get('content-range')?.startsWith('bytes '+start+'-'))throw Error('下载进度不匹配，请清理未完成缓存后重试')
  }else start=0
  let done=start
  progress(done)
  await pipeline(Readable.fromWeb(response.body),new Transform({transform(data,encoding,next){
    done+=data.length
    if(done>row.bytes)return next(Error(row.name+' 下载内容大小不符'))
    progress(done)
    next(null,data)
  }}),fs.createWriteStream(partial,{flags:start?'a':'w'}),{signal})
  if(done!==row.bytes)throw Error('下载未完成，可继续下载')
  if(await digest(partial)!==row.sha256){
    fs.renameSync(partial,partial+'.invalid-'+Date.now())
    throw Error(row.name+' 校验失败，未替换原文件')
  }
  const backup=row.path+'.backup-'+Date.now()
  if(fs.existsSync(row.path))fs.renameSync(row.path,backup)
  try{
    fs.renameSync(partial,row.path)
    if(fs.existsSync(backup))fs.rmSync(backup,{force:true})
  }
  catch(error){if(fs.existsSync(backup))fs.renameSync(backup,row.path);throw error}
}

async function download(row,get,progress,signal,choice='auto',onSource=()=>{}){
  const list=pickSources(row.url,choice)
  let lastErr=null
  for(const src of list){
    onSource(src)
    try{
      await downloadFrom(row,src.url,get,progress,signal)
      return src
    }catch(err){
      if(err?.name==='AbortError'||signal?.aborted)throw err
      lastErr=err
    }
  }
  throw lastErr||Error(row.name+' 下载失败')
}
module.exports={locations,scan,verify,download,clearCache,sourcesFor}
