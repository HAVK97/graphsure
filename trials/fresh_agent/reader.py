"""The stand-in for a non-expert: it sees only what the person saw, and answers six questions."""

import json,glob,urllib.request,concurrent.futures as c,os
Q=["What leaves my computer, if anything?","Which outside service does it go to?","What does it cost, and what is the most it can cost?","Was my graph changed?","Does this mean the facts in my graph are right?","What should I do next, or what am I being asked to decide?"]
def ask(sys_,user):
    r=urllib.request.Request('https://api.openai.com/v1/responses',json.dumps({"model":"gpt-6-luna","instructions":sys_,"input":user,"text":{"format":{"type":"json_object"}}}).encode(),{'Content-Type':'application/json','Authorization':'Bearer x'})
    d=json.load(urllib.request.urlopen(r,timeout=110)); return json.loads([x for o in d['output'] if o['type']=='message' for x in o['content']][0]['text'])
def run(f):
    t=open(f).read()
    a=ask("You own the documents but aren't technical: you don't write code and don't know what a knowledge graph tool does inside. Answer only from the conversation. If it doesn't tell you, or you can't follow it, say 'I can't tell'. Reply as JSON: {\"answers\": [six short strings], \"confusing\": [up to 3 words or sentences you didn't understand]}", t+"\n\nReply as JSON. Questions:\n"+"\n".join(f"{i+1}. {q}" for i,q in enumerate(Q)))
    return os.path.basename(f),a
fs=sorted(glob.glob(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'conversations', '*.md')))
with c.ThreadPoolExecutor(8) as p:
    for n,a in p.map(run,fs):
        print('##',n); [print('  ',i+1,x) for i,x in enumerate(a['answers'])]; print('   confusing:',a['confusing'])
