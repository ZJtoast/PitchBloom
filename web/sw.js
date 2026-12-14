const key='pitchbloom-static-5'
const files=['./','index.html','pitch.js','capture.js','worker.js','style.css','piano.js','app.js','view.js','motion.js','music.js','analysis.js','mark.svg?v=pb-spectrum','favicon.ico?v=pb-spectrum','icon-192.png?v=pb-spectrum','icon-512.png?v=pb-spectrum','app.webmanifest?v=pb-spectrum']
const assets = new Set(files.map(f=>new URL(f,self.registration.scope).href))
self.oninstall=e=>e.waitUntil(caches.open(key).then(c=>c.addAll(files)).then(()=>self.skipWaiting()))
self.onactivate=e=>e.waitUntil((async()=>{
  for(const old of await caches.keys()){
    if(/^pitchbloom-static-[1-4]$/.test(old)||/^xgbc-static-[1-7]$/.test(old))await caches.delete(old)
  }
  await self.clients.claim()
})())
self.onfetch=e=>{
  if(e.request.method==='GET' && assets.has(e.request.url))
    e.respondWith(fetch(e.request).then(response=>{
      if(response.ok) caches.open(key).then(c=>c.put(e.request,response.clone()))
      return response
    }).catch(()=>caches.open(key).then(c=>c.match(e.request))))
}
