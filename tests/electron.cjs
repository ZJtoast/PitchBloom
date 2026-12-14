'use strict'
const fs=require('node:fs')
const path=require('node:path')
const assert=require('node:assert/strict')
const {app}=require('electron')
const {Engine}=require('../desktop/engine.cjs')
const store=path.resolve('build/electron-check')
fs.mkdirSync(store,{recursive:true})
const log=path.join(store,'result.txt')
fs.writeFileSync(log,'')
const report=text=>fs.appendFileSync(log,text+'\n')
const call=Engine.prototype.call
app.commandLine.appendSwitch('mute-audio')
Engine.prototype.call=async function(action,data){
  if(action==='frames')return {hz:[],draft:[],start:0,committed:0,quiet:true}
  if(['start','stop','pauseMusic','mic'].includes(action))return {}
  if(action==='micFrames')return {start:0,hz:[],quiet:true}
  return call.call(this,action,data)
}
const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms))
async function inspect(win){
  const wc=win.webContents,run=script=>wc.executeJavaScript(script)
  async function wait(condition){
    for(let i=0;i<180;i++){
      try{if(await run(condition))return}catch{}
      await sleep(100)
    }
    throw Error('timeout '+condition+' '+wc.getURL()+' '+(await run('document.body.innerText.slice(0,450)')))
  }
  async function snap(name){
    await sleep(360)
    const shot=await wc.capturePage()
    fs.writeFileSync(path.join(store,name+'.png'),shot.toPNG())
  }
  wc.on('console-message',(e)=>{if(e.level==='error')report('ERROR '+e.message)})
  if(process.env.PB_TEST_EMPTY){
    await wait('document.getElementById("download")?.offsetWidth>0')
    assert.equal(await run("document.getElementById('graph')===null"),true)
    await snap('setup')
    report('PASS missing models block practice')
    win.close();return
  }
  await wait("typeof ready!=='undefined'&&ready&&running&&!busy")
  report('PASS original studio '+await run("[systemReady,$('quality').value,$('compare').value,$('span').value,library.length].join(' ')"))
  assert(await run("system()&&$('go').hidden&&$('quality').options.length===3"))
  await run("$('settings').click();$('theme').value='dark';$('theme').onchange();$('openHelp').click()")
  assert(await run("$('help').open&&document.documentElement.classList.contains('dark')"))
  await run("$('help').close();$('prefs').close();$('theme').value='light';$('theme').onchange();$('mode').value='replay';$('mode').onchange()")
  await wait("!busy&&audio.paused&&!live()")
  report('PASS theme / help / replay paused')
  if(await run("library.some(x=>x.name==='rec_20261212_232452')")){
    await run("task(()=>openTake(library.find(x=>x.name==='rec_20261212_232452')))")
    await wait('!busy&&song&&audio.readyState>=2')
    await run("audio.pause(); seek(21); $('trackText').setAttribute('aria-pressed','true');relayout()")
    await wait("!audio.seeking&&Math.abs(viewTime-21)<.1")
    assert(await run('paintedNotes.length===0'))
    await run('seek(47)')
    await wait("!audio.seeking&&paintedNotes.length>0")
    report('Japanese notes,words,groups: '+await run('[timeline().notes.length,timeline().words.length,timeline().groups.length].join(" ")'))
    assert(await run('timeline().groups.length>0&&!$("lyrics").hidden&&!$("stems").hidden'))
    for(const i of [1,2,0]){
      await run("$('stems').children["+i+"].click()")
      await wait("audio.readyState>=2&&!audio.seeking")
      assert(await run("stem==='"+i+"'&&Math.abs(audio.currentTime-47)<.1&&audio.paused"))
    }
    report('PASS three stems keep 47s')
    await run("$('chords').click();$('beats').click()")
    await wait("!$('harmony').hidden&&!$('tempo').hidden&&$('harmony').textContent!=='和弦 分析中…'&&!$('tempo').textContent.includes('分析中')")
    report('chords and beats '+await run("[$('harmony').textContent,$('tempo').textContent].join(' ')"))
    assert(await run("!$('harmony').textContent.includes('失败')&&!$('tempo').textContent.includes('失败')"))
    await snap('real')
  }
  report('PASS')
  win.close()
}
function fail(e){report('FAIL '+e.stack);app.exit(1)}
module.exports={store,inspect,fail}
