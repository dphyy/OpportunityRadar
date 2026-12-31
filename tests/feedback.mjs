import assert from "node:assert/strict"
import {handle, keyboard} from "../supabase/functions/feedback/handler.mjs"

const rows = [1,2,3].map(ordinal => ({
  ordinal, selected: ordinal === 2, verdict: ordinal===2 ? false : null,
  token_id: crypto.randomUUID()
}))
const layout = keyboard(rows).inline_keyboard
assert.equal(layout[0][2].callback_data,"p."+rows[2].token_id)
assert.equal(layout[1][1].text,"✓ Not interested")
assert.equal(layout[1][2].callback_data,"c."+rows[1].token_id)
let records=0
const edits=[]
const service={
  secret:crypto.randomUUID(),chat:"5", enabled:true,
  record:async (...args)=>{
    records++
    assert.deepEqual(args,[10,rows[1].token_id,42,"y"])
    return rows
  },
  telegram: async name=>edits.push(name)
}
const q={id:"example",from:{id:5,is_bot:false},message:{chat:{id:5,type:"private"},message_id:10},data:layout[1][0].callback_data}
function send(query,secret=service.secret){
  return handle(new Request("https://example.org",{
    method:"POST", headers:{"X-Telegram-Bot-Api-Secret-Token":secret},
    body:JSON.stringify({callback_query:query,update_id:42})
  }),service)
}
assert.equal((await send(q,"")).status,403)
await send({...q,from:{id:6,is_bot:false}})
await send({...q,message:{...q.message,chat:{id:5,type:"group"}}})
await send({...q,message:{...q.message,chat:{id:6,type:"private"}}})
assert.equal(records,0)
assert.equal((await send(q)).status,200)
assert.deepEqual(edits,["answerCallbackQuery","editMessageReplyMarkup"])


service.enabled=false
assert.equal((await send(q)).status,200)
assert.equal(records,1)
assert.equal(edits.length,2)
service.enabled=true
await send({...q,from:{id:"5",is_bot:false}})
await send({...q,from:{id:5,is_bot:true}})
assert.equal(records,1)
const launch = "https://example.org/?batch="+crypto.randomUUID()
rows[0].app_url=launch
service.telegram=async (method,body)=>edits.push([method,body])
await send({...q,message:{...q.message,reply_markup:{inline_keyboard:[[{web_app:{url:"https://ignored.invalid"}}]]}}})
assert.equal(edits.at(-1)[1].reply_markup.inline_keyboard[0][0].web_app.url,launch)
