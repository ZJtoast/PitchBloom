'use strict'
// Pulse detection on the original clock. Short energy changes in the low and
// high bands catch both kick and snare attacks without tracking vocal pitch.
function detectBeats(pcm,rate){
 const hop=Math.round(rate/100),n=Math.floor(pcm.length/hop)
 const empty={bpm:0,beats:[]}
 if(n<180)return empty
 const flux=new Float32Array(n)
 let low=0,prev=0,bass=0,high=0
 for(let frame=0;frame<n;frame++){
  let a=0,b=0
  for(let j=frame*hop;j<(frame+1)*hop;j++){
   const sample=pcm[j]
   low+=.095*(sample-low)
   a+=low*low;b+=(sample-prev)**2;prev=sample
  }
  a=Math.log1p(500*a/hop);b=Math.log1p(500*b/hop)
  flux[frame]=Math.max(0,a-bass)+Math.max(0,b-high)
  bass=a;high=b
 }
 const peaks=new Float32Array(n)
 for(let i=0;i<n;i++){
  let sum=0
  for(let j=Math.max(0,i-12);j<=Math.min(n-1,i+12);j++)sum+=flux[j]
  const value=Math.max(0,flux[i]-sum/20)
  peaks[i]+=value
  if(i)peaks[i-1]+=value*.55
  if(i+1<n)peaks[i+1]+=value*.55
 }
 const corr=new Float64Array(Math.min(305,n-1))
 for(let lag=0;lag<corr.length;lag++){
  for(let i=lag;i<n;i++)corr[lag]+=peaks[i]*peaks[i-lag]
 }
 if(corr[0]<.05)return empty
 let score=0,period=0
 const strength=k=>(corr[k]||0)+.42*((corr[k-1]||0)+(corr[k+1]||0))
 for(let lag=31;lag<=100;lag++){
  const bias=Math.exp(-.19*Math.log2(lag/50)**2)
  const value=(strength(lag)+.38*strength(2*lag)+.18*strength(3*lag))*bias
  if(value>score){period=lag;score=value}
 }
 if(score<.31*corr[0])return empty
 // An off-grid pulse can have a stronger peak at twice its period.
 // Retain the faster pulse when the intervening attacks are equally strong.
 if(period>=62){
  const half=Math.floor(period/2)
  const faster=strength(half)>strength(half+1)?half:half+1
  if(strength(faster)>.81*strength(period))period=faster
 }
 const a=corr[period-1],b=corr[period],c=corr[period+1]
 period+=Math.max(-.5,Math.min(.5,.5*(a-c)/(a-2*b+c||1)))
 // Follow local tempo drift, periodically checking against nearby attacks.
 let phase=0,peak=0
 for(let i=0;i<period;i++){
  let sum=0
  for(let j=i;j<Math.min(n,1600);j+=period)sum+=peaks[Math.round(j)]||0
  if(sum>peak){peak=sum;phase=i}
 }
 if(phase>period-.55)phase=0
 const beats=[]
 let step=period,strong=0
 for(let expected=phase;expected<n;){
  let hit=expected,best=0
  for(let i=Math.max(0,Math.ceil(expected-step*.17));i<=Math.min(n-1,expected+step*.17);i++){
   const value=peaks[i]*Math.exp(-.5*((i-expected)/(.075*step))**2)
   if(value>best){best=value;hit=i}
  }
  if(best>Math.sqrt(corr[0]/n)*.4)strong++
  else hit=expected
  beats.push(hit*hop/rate)
  step=Math.min(period*1.12,Math.max(period*.88,step*.94+.06*period+.08*(hit-expected)))
  expected+=step+.74*(hit-expected)
 }
 if(strong<Math.max(3,beats.length*.25))return empty
 return {bpm:Math.round(60*rate/hop/period),beats}
}

// Hann-windowed FFT, interpolated local peaks folded into 12 pitch classes.
function spectrumReader(pcm,rate){
 const n=4096,re=new Float32Array(n),im=new Float32Array(n)
 const win=new Float32Array(n),rev=new Uint16Array(n),power=new Float32Array(n/2)
 const cos=new Float32Array(n/2),sin=new Float32Array(n/2)
 for(let i=0;i<n;i++){
  win[i]=.5-.5*Math.cos(2*Math.PI*i/n)
  rev[i]=(rev[i>>1]>>1)|((i&1)<<11)
  if(i<n/2){cos[i]=Math.cos(-2*Math.PI*i/n);sin[i]=Math.sin(-2*Math.PI*i/n)}
 }
 return time=>{
  const start=Math.round(time*rate)-n/2
  im.fill(0)
  for(let i=0;i<n;i++)re[rev[i]]=win[i]*(pcm[start+i]||0)
  for(let m=2;m<=n;m*=2){
   for(let i=0;i<n;i+=m)for(let j=0;j<m/2;j++){
    const k=j*n/m,l=i+j,r=l+m/2
    const a=re[r]*cos[k]-im[r]*sin[k],b=re[r]*sin[k]+im[r]*cos[k]
    re[r]=re[l]-a;im[r]=im[l]-b;re[l]+=a;im[l]+=b
   }
  }
  const end=Math.ceil(1650*n/rate)
  let max=0
  for(let k=1;k<=end+1;k++){
   power[k]=re[k]**2+im[k]**2
   max=Math.max(max,power[k])
  }
  const chroma=new Float32Array(12)
  if(max<.025)return chroma
  for(let k=Math.ceil(48*n/rate);k<end;k++){
   const a=power[k-1],b=power[k],c=power[k+1]
   if(b<max*.0025||b<=a||b<c)continue
   const shift=.5*(Math.log(a+1e-12)-Math.log(c+1e-12))/(Math.log(a+1e-12)+Math.log(c+1e-12)-2*Math.log(b+1e-12))
   const freq=(k+shift)*rate/n,pitch=69+12*Math.log2(freq/440)
   const pc=Math.round(pitch)%12
   chroma[pc]+=(b/max)**.36*Math.exp(-3*(pitch-Math.round(pitch))**2)/(1+freq/1000)
  }
  return chroma
 }
}
const pitchClasses='C C# D D# E F F# G G# A A# B'.split(' ')
const templates=[]
for(let root=0;root<12;root++){
 for(const [suffix,tones] of Object.entries({'':[0,4,7],m:[0,3,7],dim:[0,3,6],aug:[0,4,8],
     sus4:[0,5,7],sus2:[0,2,7],'7':[0,4,7,10],maj7:[0,4,7,11],m7:[0,3,7,10]})){
  const pcs=tones.map(t=>(t+root)%12)
  const letters='CDEFGAB',natural=[0,2,4,5,7,9,11]
  const rootIndex=letters.indexOf(pitchClasses[root][0])
  const spelling=pcs.map((pc,i)=>{
   const degree=i===1&&suffix==='sus2'?1:i===1&&suffix==='sus4'?3:i*2
   const index=(rootIndex+degree)%7
   const accidental=(pc-natural[index]+18)%12-6
   return letters[index]+(accidental>=0?'#':'♭').repeat(Math.abs(accidental))
  })
  templates.push({pcs,name:pitchClasses[root]+suffix,tones:spelling,suspended:suffix.startsWith('sus')})
 }
}
function classify(chroma){
 const norm=Math.hypot(...chroma),max=Math.max(...chroma)
 if(!norm)return null
 let best=null,score=.68
 for(const chord of templates){
  const c=chord.pcs
  if(c.some(i=>chroma[i]<max*.14))continue
  const fit=c.reduce((s,i)=>s+chroma[i],0)/(norm*Math.sqrt(c.length))
  const value=fit+.045*chroma[c[0]]/max-(c.length-3)*.035-(chord.suspended ? .045 : 0)
  if(value>score){score=value;best=chord}
 }
 return best
}
function detectChords(pcm,rate){
 const read=spectrumReader(pcm,rate),end=pcm.length/rate,frames=[],out=[]
 for(let i=0;i*.1<end;i++)frames.push(read(i*.1+.05))
 for(let i=0;i<frames.length;i++){
  const chroma=new Float32Array(12)
  for(let j=Math.max(0,i-2);j<=Math.min(frames.length-1,i+2);j++){
   for(let k=0;k<12;k++)chroma[k]+=frames[j][k]*(3-Math.abs(i-j))
  }
  const chord=classify(chroma),prev=out.at(-1)
  if(!chord)continue
  if(prev&&prev.name===chord.name&&i/10-prev.end<.16)prev.end=Math.min(end,(i+1)/10)
  else out.push({start:i/10,end:Math.min(end,(i+1)/10),name:chord.name,tones:chord.tones})
 }
 const phrases=[]
 for(const chord of out){
  if(chord.end-chord.start<.28)continue
  const last=phrases.at(-1)
  if(last&&last.name===chord.name&&chord.start-last.end<.26)last.end=chord.end
  else phrases.push(chord)
 }
 return phrases
}
if(typeof module!=='undefined')module.exports={detectBeats,detectChords}
else self.onmessage=({data})=>{
 const {pcm,rate,beats,chords}=data
 const result=beats?detectBeats(pcm,rate):{}
 if(chords)result.chords=detectChords(pcm,rate)
 self.postMessage(result)
}
