// Run with Node. Exercise the real RecutPage request and event handlers in isolation.
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");
const state = new Map();
const context = {window:{}, localStorage: {getItem:k=>state.get(k),setItem:(k,v)=>state.set(k,v)}};
vm.runInNewContext(fs.readFileSync(path.join(__dirname,"../dist/recut-page.js"),"utf8"),context);
const {RecutPage,RecutPreview} = context.window.__AIV_RECUT_PAGE__;
let props, hooks=[], pos, current, sent=[], tree;
const React = {
  Fragment: "fragment",
  useState(v){ const i=pos++; if(!(i in hooks)) hooks[i]=typeof v==="function"?v():v;
    return [hooks[i], n=>{ hooks[i]=typeof n==="function"?n(hooks[i]):n; }]; },
  useRef(v){return this.useState({current:v})[0];},
  useEffect(){},
  createElement(tag,p,...children){ return {tag,p:p||{},children:children.flat(Infinity)}; }
};
const join={left:2,right:3,changes:[],note:"保留两侧",review:true,outPoint:10,inPoint:0,
  outputTime:10,choiceId:"take-safe",choiceEnd:2.4,dialogue:{leftText:"等我回来",rightText:"等我回来",leftStart:8,rightStart:0}};
const api=async (route,options)=>{
  const spec=JSON.parse(options.body);sent.push(spec);
  assert.equal(route,"/recut");
  return {stage:spec.stage,estimatedDuration:20,speed:spec.speed,paceLabel:"短剧粗剪",source:{episodes:[{},{}]},
    ...(spec.stage==="plan"?{}:{file:"movie.mp4",duration:20}),
    summary:{originalSeconds:20,cutRatioPercent:0,zeroContentCut:true,roughCut:{joins:[join],reviewCount:1,replayCount:0,packagingCount:0}}};
};
props={React, api,project:{id:"sample"},fail:e=>{throw Error(e)}};
const nodes=x=>x&&x.tag?[x,...x.children.flatMap(nodes)]:[];
function draw(page=RecutPage){pos=0;tree=page(props);current=nodes(tree);}
const button=text=>current.find(e=>e.tag==="button"&&e.children.some(t=>typeof t==="string"&&t.includes(text)));
async function click(b){ assert(b&&!b.p.disabled);await b.p.onClick();await new Promise(r=>setImmediate(r));draw(); }
(async()=>{
  draw();
  const pick=k=>click(current.find(e=>e.p["data-rhythm-key"]===k));
  assert(current.find(e=>e.p["data-rhythm"]==="viral"));
  await pick("rough");
  await click(button("生成剪辑方案"));
  const p=sent.at(-1);
  assert.equal(p.preset,"drama_rough");assert.equal(p.speed,1);assert.equal(p.paceMode,"rough");
  assert.equal(p.gapCompress,false);assert.equal(p.subtitles.burn,false);
  assert(!current.some(e=>e.p["data-testid"]==="rc-lowcut-alert"));
  await click(button("保留上集版本"));
  assert.deepEqual(sent.at(-1).approvedReplays,["take-safe"]);
  await click(button("生成可播放预览"));
  assert.equal(sent.at(-1).stage,"preview");
  assert.deepEqual(sent.at(-1).approvedReplays,["take-safe"]);
  const video={scrollIntoView(){},play:async()=>{}};
  const seek=()=>button("从接缝前").p.onClick({currentTarget:{closest:()=>({querySelector:()=>video})}});
  seek();assert.equal(video.currentTime,7);
  await click(button("撤销选版"));assert.deepEqual(sent.at(-1).approvedReplays,[]);
  await pick("viral");await click(button("生成剪辑方案"));
  assert.equal(sent.at(-1).speed,1.22);assert.equal(sent.at(-1).subtitles.burn,true);
  hooks=[];draw(RecutPreview);seek();assert.equal(video.currentTime,7);
  console.log("OK: default, rough settings, choices/undo, preview, seek, old profile, review page");
})().catch(e=>{ console.error(e);process.exitCode=1; });
