import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import vm from 'node:vm';
class Element {
  children=[];listeners={};textContent='';value='';disabled=false;
  append(...items){this.children.push(...items);}
  replaceChildren(){this.children=[];}
  setAttribute(){}
  addEventListener(name,listener){this.listeners[name]=listener;}
  focus(){this.focused=true;}
}
const elements=Object.fromEntries(['message','reviews','resume'].map(id=>[id,new Element()]));
let rows=[{record:'shot-01/visual-review/decision.json',status:'failed',shot_index:0,label:'Ducks',image_count:1,review:{issues:['Original issue']}}];
let state={state:'error',error:'Blocked',unity_quality:{failed_shots:[0]}};
const posts=[];
const context=vm.createContext({URLSearchParams,location:{search:'?project=fixture'},
  document:{getElementById:id=>elements[id],createElement:()=>new Element()},
  setTimeout:()=>{},fetch:async(url,options)=>{
    if(options?.method==='POST'){
      assert.equal(options.headers['X-Studio-Request'],'1');
      posts.push({url,body:JSON.parse(options.body)});
      if(url.endsWith('/visual-reviews'))rows=[{...rows[0],status:posts.at(-1).body.approve?'approved':'failed',reviewer:'human'}];
      else state={state:'planning'};
    }
    return {ok:true,json:async()=>url.includes('visual-reviews')?rows:state};
  }});
vm.runInContext(await readFile(new URL('../codex_blender/web/visual-review.js',import.meta.url),'utf8'),context);
await vm.runInContext('load()',context);
let article=elements.reviews.children[0];
assert.equal(article.children[4].textContent,'Duyệt cảnh này');
article.children[5].listeners.click();
assert.equal(posts.length,0);
assert.ok(elements.message.textContent.includes('mô tả lỗi'));
vm.runInContext('container.children[0].children[3].value="Reviewed the frames"',context);
await vm.runInContext('container.children[0].children[4].listeners.click()',context);
await new Promise(resolve=>setImmediate(resolve));
assert.equal(posts[0].body.approve,true);
assert.equal(posts[0].body.note,'Reviewed the frames');
assert.equal(posts[0].body.record,rows[0].record);
await elements.resume.listeners.click();
assert.equal(posts[1].url,'/api/processes/fixture/resume');
assert.equal(elements.reviews.children[0].children[4].disabled,true);
console.log('Visual review approve, reject validation, resume and busy controls passed');
